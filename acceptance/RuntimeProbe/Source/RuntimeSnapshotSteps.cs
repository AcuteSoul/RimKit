using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.Serialization;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using HarmonyLib;
using RimWorld;
using RimWorks.Pickle;
using Verse;

namespace RimKit.Acceptance
{
    [PickleSteps]
    public sealed class RuntimeSnapshotSteps
    {
        private const int MaxDefs = 16;
        private const int MaxComponents = 64;
        private const int MaxAssemblies = 512;
        private const int MaxRegistrations = 1024;
        private const string SnapshotName = "runtime-snapshot.json";

        [Then("RimKit snapshots loaded Defs {string}")]
        public void Capture(PickleContext context, string selection)
        {
            var requests = selection.Split(',').Select(item => item.Trim()).ToArray();
            context.Require(requests.Length <= MaxDefs && requests.Distinct().Count() == requests.Length
                && requests.All(item => Regex.IsMatch(item, @"\A(?:ThingDef|JobDef)/[A-Za-z0-9_.-]{1,128}\z")),
                $"Request one to {MaxDefs} unique ThingDef/NAME or JobDef/NAME values.");
            Map map = Find.CurrentMap;
            context.Require(map != null && Find.TickManager != null, "Expected a loaded map before capture.");

            var assemblies = AppDomain.CurrentDomain.GetAssemblies().Where(assembly => !assembly.IsDynamic)
                .OrderBy(assembly => assembly.FullName, StringComparer.Ordinal).Take(MaxAssemblies + 1).ToArray();
            var snapshot = new Snapshot
            {
                run_id = ProbeSteps.RunId,
                process_id = ProbeSteps.ProcessId(),
                captured_at_utc = DateTime.UtcNow.ToString("o", CultureInfo.InvariantCulture),
                game_version = VersionControl.CurrentVersionStringWithRev,
                platform = Environment.OSVersion.Platform.ToString(),
                clr_version = Environment.Version.ToString(),
                active_mods = LoadedModManager.RunningModsListForReading.Select(mod => mod.PackageIdPlayerFacing).ToArray(),
                map_loaded = map != null,
                ticks_game = Find.TickManager.TicksGame,
                defs = requests.Select(ObserveDef).ToArray(),
                assemblies = assemblies.Take(MaxAssemblies).Select(ObserveAssembly).ToArray(),
                assemblies_truncated = assemblies.Length > MaxAssemblies,
                harmony = ObserveHarmony()
            };

            byte[] raw = Encoding.UTF8.GetBytes(ProbeSteps.Serialize(snapshot));
            string path = Path.Combine(GenFilePaths.SaveDataFolderPath, SnapshotName);
            using (var stream = new FileStream(path, FileMode.CreateNew, FileAccess.Write))
                stream.Write(raw, 0, raw.Length);
            using (var sha = SHA256.Create())
            {
                string digest = BitConverter.ToString(sha.ComputeHash(raw)).Replace("-", "").ToLowerInvariant();
                Log.Message($"RIMKIT_RUNTIME_SNAPSHOT {snapshot.run_id} {snapshot.process_id} {digest} {SnapshotName}");
            }
        }

        private static DefObservation ObserveDef(string request)
        {
            string[] parts = request.Split('/');
            var row = new DefObservation { def_type = parts[0], def_name = parts[1] };
            if (row.def_type == "ThingDef")
            {
                ThingDef def = DefDatabase<ThingDef>.GetNamedSilentFail(row.def_name);
                if (def == null)
                    return row;
                row.status = "observed";
                row.package_id = def.modContentPack?.PackageIdPlayerFacing;
                row.fields = new[]
                {
                    Field("stackLimit", def.stackLimit),
                    Field("thingClass", def.thingClass?.FullName),
                    Field("category", def.category.ToString()),
                    Field("useHitPoints", def.useHitPoints),
                    Field("tickerType", def.tickerType.ToString()),
                    Field("selectable", def.selectable),
                    Field("drawerType", def.drawerType.ToString()),
                    Field("drawGUIOverlay", def.drawGUIOverlay)
                };
                if (def.comps != null)
                {
                    row.components_truncated = def.comps.Count > MaxComponents;
                    row.components = def.comps.Take(MaxComponents).Select(comp => new ComponentDeclaration
                    {
                        properties_class = comp.GetType().FullName,
                        component_class = comp.compClass?.FullName
                    }).ToArray();
                }
            }
            else
            {
                JobDef def = DefDatabase<JobDef>.GetNamedSilentFail(row.def_name);
                if (def == null)
                    return row;
                row.status = "observed";
                row.package_id = def.modContentPack?.PackageIdPlayerFacing;
                row.fields = new[] { Field("driverClass", def.driverClass?.FullName) };
            }
            return row;
        }

        private static FieldObservation Field(string name, object value) => new FieldObservation { field = name, value = value };

        private static AssemblyObservation ObserveAssembly(Assembly assembly) => new AssemblyObservation
        {
            name = assembly.GetName().Name,
            version = assembly.GetName().Version.ToString(),
            mvid = assembly.ManifestModule.ModuleVersionId.ToString(),
            path = string.IsNullOrEmpty(assembly.Location) ? null : assembly.Location
        };

        private static string DescribeMethod(MethodBase method) => $"{method.DeclaringType?.FullName ?? "<dynamic>"}::{method}";

        private static HarmonyObservation ObserveHarmony()
        {
            var registrations = new List<PatchRegistration>();
            var result = new HarmonyObservation { status = "observed" };
            try
            {
                foreach (MethodBase original in Harmony.GetAllPatchedMethods().OrderBy(DescribeMethod, StringComparer.Ordinal))
                {
                    Patches info = Harmony.GetPatchInfo(original);
                    if (info == null)
                        continue;
                    AddPatches(registrations, original, "prefix", info.Prefixes);
                    AddPatches(registrations, original, "postfix", info.Postfixes);
                    AddPatches(registrations, original, "transpiler", info.Transpilers);
                    AddPatches(registrations, original, "finalizer", info.Finalizers);
                    if (registrations.Count > MaxRegistrations)
                        break;
                }
            }
            catch (Exception error)
            {
                result.status = registrations.Count == 0 ? "unavailable" : "partial";
                result.problem = error.GetType().FullName;
            }
            result.truncated = registrations.Count > MaxRegistrations;
            result.registrations = registrations.Take(MaxRegistrations).ToArray();
            return result;
        }

        private static void AddPatches(List<PatchRegistration> registrations, MethodBase target, string kind, IEnumerable<Patch> patches)
        {
            foreach (Patch patch in patches.Take(MaxRegistrations + 1 - registrations.Count))
            {
                MethodInfo method = patch.PatchMethod;
                registrations.Add(new PatchRegistration
                {
                    target = DescribeMethod(target),
                    target_assembly = target.Module.Assembly.GetName().Name,
                    kind = kind,
                    owner = patch.owner,
                    patch_method = DescribeMethod(method),
                    patch_assembly = method.Module.Assembly.GetName().Name,
                    priority = patch.priority,
                    index = patch.index
                });
            }
        }

        [DataContract]
        private sealed class Snapshot
        {
            [DataMember] public int schema = 1;
            [DataMember] public string source = "rimkit.runtime_probe";
            [DataMember] public string phase = "post_def_load";
            [DataMember] public string run_id;
            [DataMember] public int process_id;
            [DataMember] public string captured_at_utc;
            [DataMember] public string game_version;
            [DataMember] public string platform;
            [DataMember] public string clr_version;
            [DataMember] public string[] active_mods;
            [DataMember] public bool map_loaded;
            [DataMember] public int ticks_game;
            [DataMember] public DefObservation[] defs;
            [DataMember] public AssemblyObservation[] assemblies;
            [DataMember] public bool assemblies_truncated;
            [DataMember] public HarmonyObservation harmony;
        }

        [DataContract]
        private sealed class DefObservation
        {
            [DataMember] public string def_type;
            [DataMember] public string def_name;
            [DataMember] public string status = "missing";
            [DataMember] public string package_id;
            [DataMember] public FieldObservation[] fields = Array.Empty<FieldObservation>();
            [DataMember] public ComponentDeclaration[] components = Array.Empty<ComponentDeclaration>();
            [DataMember] public bool components_truncated;
        }

        [DataContract]
        private sealed class FieldObservation
        {
            [DataMember] public string field;
            [DataMember] public object value;
        }

        [DataContract]
        private sealed class ComponentDeclaration
        {
            [DataMember] public string properties_class;
            [DataMember] public string component_class;
        }

        [DataContract]
        private sealed class AssemblyObservation
        {
            [DataMember] public string name;
            [DataMember] public string version;
            [DataMember] public string mvid;
            [DataMember] public string path;
        }

        [DataContract]
        private sealed class HarmonyObservation
        {
            [DataMember] public string status;
            [DataMember] public string problem;
            [DataMember] public bool truncated;
            [DataMember] public PatchRegistration[] registrations;
        }

        [DataContract]
        private sealed class PatchRegistration
        {
            [DataMember] public string target;
            [DataMember] public string target_assembly;
            [DataMember] public string kind;
            [DataMember] public string owner;
            [DataMember] public string patch_method;
            [DataMember] public string patch_assembly;
            [DataMember] public int priority;
            [DataMember] public int index;
        }
    }
}
