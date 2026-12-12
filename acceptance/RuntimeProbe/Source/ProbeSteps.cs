using Verse;
using RimWorld;
using System;
using System.Diagnostics;
using System.IO;
using System.Globalization;
using System.Linq;
using System.Runtime.Serialization;
using System.Runtime.Serialization.Json;
using System.Security.Cryptography;
using System.Text;
using System.Threading.Tasks;
using RimWorks.Pickle;
using Verse.AI;

namespace RimKit.Acceptance
{
    [StaticConstructorOnStartup]
    public static class ProbeStartup
    {
        public const string ReadyMarker = "RIMKIT_RUNTIME_READY";

        static ProbeStartup()
        {
            Log.Message(ReadyMarker);
        }
    }

    public sealed class ProbeState : GameComponent
    {
        public int Value;
        public int ProbeJobEffects;
        public JobCondition? LastProbeJobCondition;

        public ProbeState(Game game) { }

        public override void ExposeData()
        {
            Scribe_Values.Look(ref Value, "rimkitRuntimeProbeValue", 0);
            Scribe_Values.Look(ref ProbeJobEffects, "rimkitRuntimeProbeJobEffects", 0);
        }
    }

    [PickleSteps]
    public sealed class ProbeSteps
    {
        private const int PersistedValue = 16487;
        private const string SaveName = "rimkit-runtime-probe";
        private const string SaveScenario = "RimKit verifies persisted game state";

        [Then("RimKit observes advancing ticks and stack limit {int} for {string}")]
        public async Task ObserveGame(PickleContext context, int expected, string defName)
        {
            Observation before = Observe(1, defName);
            context.Assert(before.map_loaded && before.ticks_game.HasValue, "Expected a loaded map and tick manager.");
            context.Assert(before.target.value == expected, $"Expected ThingDef {defName} with stackLimit {expected}.");
            await context.WaitTicks(5);
            Observation after = Observe(2, defName);
            context.Assert(after.map_loaded && after.ticks_game > before.ticks_game, "Expected game ticks to advance.");
        }

        [Given("RimKit records a value in the game component")]
        public void SetSavedState(PickleContext context)
        {
            Game game = Current.Game;
            game.GetComponent<ProbeState>().Value = PersistedValue;
            context.Set(game);
        }

        [Then("RimKit verifies the saved game component after reload")]
        public void VerifySavedState(PickleContext context)
        {
            Game reloaded = Current.Game;
            bool newGame = !ReferenceEquals(reloaded, context.Get<Game>());
            int value = reloaded.GetComponent<ProbeState>().Value;
            context.Assert(newGame, "Expected a new Game after reload.");
            context.Assert(value == PersistedValue, "Expected the game component value to survive reload.");

            WriteSaveReport(SaveName, SaveScenario,
                Assertion.Compare("new_game_after_reload", true, newGame),
                Assertion.Compare("game_component_value", PersistedValue, value));
        }

        internal static void WriteSaveReport(string saveName, string scenario, params Assertion[] assertions)
        {
            string digest;
            using (var stream = File.OpenRead(GenFilePaths.FilePathForSavedGame(saveName)))
            using (var sha = SHA256.Create())
                digest = BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();

            string json = Serialize(new SaveObservation
            {
                run_id = RunId,
                process_id = ProcessId(),
                scenario = scenario,
                save_name = saveName,
                save_sha256 = digest,
                assertions = assertions
            });
            File.WriteAllText(Path.Combine(GenFilePaths.SaveDataFolderPath, "save-reload.json"), json);
            Log.Message("RIMKIT_SAVE_RELOAD " + json);
        }

        internal static string RunId =>
            Environment.GetEnvironmentVariable("RIMKIT_RUN_ID") ?? throw new InvalidOperationException("RimKit run ID missing.");

        internal static int ProcessId()
        {
            using (var process = Process.GetCurrentProcess())
                return process.Id;
        }

        private static Observation Observe(int sequence, string defName)
        {
            ThingDef def = DefDatabase<ThingDef>.GetNamedSilentFail(defName);
            var observation = new Observation
            {
                run_id = RunId,
                process_id = ProcessId(),
                sequence = sequence,
                game_version = VersionControl.CurrentVersionStringWithRev,
                active_mods = LoadedModManager.RunningModsListForReading.Select(mod => mod.PackageIdPlayerFacing).ToArray(),
                map_loaded = Find.CurrentMap != null,
                ticks_game = Current.Game == null ? null : (int?)Find.TickManager?.TicksGame,
                ready = true,
                target = new Target { def_name = defName, field = "stackLimit", value = def?.stackLimit }
            };
            Log.Message("RIMKIT_PROBE " + Serialize(observation));
            return observation;
        }

        internal static string Serialize<T>(T observation)
        {
            using (var stream = new MemoryStream())
            {
                new DataContractJsonSerializer(typeof(T)).WriteObject(stream, observation);
                return Encoding.UTF8.GetString(stream.ToArray());
            }
        }

        [DataContract]
        private sealed class Observation
        {
            [DataMember] public int schema = 1;
            [DataMember] public string run_id;
            [DataMember] public int process_id;
            [DataMember] public int sequence;
            [DataMember] public string game_version;
            [DataMember] public string[] active_mods;
            [DataMember] public bool map_loaded;
            [DataMember] public int? ticks_game;
            [DataMember] public bool ready;
            [DataMember] public Target target;
        }

        [DataContract]
        private sealed class Target
        {
            [DataMember] public string def_name;
            [DataMember] public string field;
            [DataMember] public int? value;
        }

        [DataContract]
        private sealed class SaveObservation
        {
            [DataMember] public int schema = 1;
            [DataMember] public bool save_reload_passed = true;
            [DataMember] public string run_id;
            [DataMember] public int process_id;
            [DataMember] public string scenario;
            [DataMember] public string save_name;
            [DataMember] public string save_sha256;
            [DataMember] public Assertion[] assertions;
        }

        [DataContract]
        internal sealed class Assertion
        {
            [DataMember] public string name;
            [DataMember] public string expected;
            [DataMember] public string observed;

            public static Assertion Compare(string name, bool expected, bool observed) => new Assertion
            {
                name = name, expected = expected ? "true" : "false", observed = observed ? "true" : "false"
            };

            public static Assertion Compare(string name, int expected, int observed) => new Assertion
            {
                name = name, expected = expected.ToString(CultureInfo.InvariantCulture),
                observed = observed.ToString(CultureInfo.InvariantCulture)
            };
        }
    }
}
