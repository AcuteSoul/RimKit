using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using RimWorld;
using RimWorks.Pickle;
using Verse;
using Verse.AI;

namespace RimKit.Acceptance
{
    [PickleSteps]
    public sealed class RuntimeBehaviorSteps
    {
        private const string ProbeJobName = "RimKit_RuntimeProbeWait";
        private const string SaveName = "rimkit-runtime-behavior";
        private const string ScenarioName = "RimKit verifies job interruption completion and persistence";

        [Then("a spawned {string} has the instantiated component {string}")]
        public void VerifyComponent(PickleContext context, string defName, string componentClass)
        {
            Map map = Find.CurrentMap;
            ThingDef def = DefDatabase<ThingDef>.GetNamedSilentFail(defName);
            context.Require(map != null && def != null, $"Expected a loaded map and ThingDef {defName}.");
            bool found = map.listerThings.ThingsOfDef(def).OfType<ThingWithComps>().Any(thing => thing.Spawned
                && thing.AllComps.Any(comp => comp.GetType().FullName == componentClass));
            context.Assert(found, $"Expected a spawned {defName} with a component instance of {componentClass}.");
        }

        [Then("loaded job {string} uses driver {string}")]
        public void VerifyJobDef(PickleContext context, string defName, string driverClass)
        {
            JobDef def = DefDatabase<JobDef>.GetNamedSilentFail(defName);
            context.Assert(def?.driverClass?.FullName == driverClass && typeof(JobDriver).IsAssignableFrom(def.driverClass),
                $"Expected JobDef {defName} with driver {driverClass}.");
        }

        [When("RimKit interrupts its probe job and then runs it to completion")]
        public async Task RunProbeJob(PickleContext context)
        {
            Game game = Current.Game;
            Map map = Find.CurrentMap;
            JobDef def = DefDatabase<JobDef>.GetNamedSilentFail(ProbeJobName);
            context.Require(map != null && def?.driverClass == typeof(ProbeJobDriver), "Expected a map and the probe JobDef.");
            ProbeState state = game.GetComponent<ProbeState>();
            context.Require(state.ProbeJobEffects == 0, "Expected no previous probe job effects in this fixture.");

            IntVec3 cell = GenRadial.RadialCellsAround(map.Center, 30f, true).Where(candidate =>
                candidate.InBounds(map) && candidate.Standable(map) && candidate.GetThingList(map).Count == 0)
                .DefaultIfEmpty(IntVec3.Invalid).First();
            context.Require(cell.IsValid, "A clear standable cell is required for the probe pawn.");
            Pawn pawn = PawnGenerator.GeneratePawn(PawnKindDefOf.Colonist, Faction.OfPlayer);
            GenSpawn.Spawn(pawn, cell, map);
            context.Require(!pawn.Downed && !pawn.InMentalState, "The probe pawn must be able to work.");

            Job first = JobMaker.MakeJob(def);
            pawn.jobs.StartJob(first, JobCondition.InterruptForced);
            context.Assert(pawn.CurJob == first && pawn.jobs.curDriver is ProbeJobDriver, "Expected the probe driver to be running.");
            await context.WaitTicks(5);
            context.Assert(pawn.CurJob == first && state.ProbeJobEffects == 0, "The first job should still be waiting without effects.");
            pawn.jobs.EndCurrentJob(JobCondition.InterruptForced, startNewJob: false);
            context.Assert(state.LastProbeJobCondition == JobCondition.InterruptForced && state.ProbeJobEffects == 0,
                "Expected forced interruption without applying the effect.");

            state.LastProbeJobCondition = null;
            Job second = JobMaker.MakeJob(def);
            pawn.jobs.StartJob(second, JobCondition.InterruptForced);
            context.Assert(pawn.CurJob == second && pawn.jobs.curDriver is ProbeJobDriver, "Expected a second probe job to start.");
            await context.AssertEventually(() => state.LastProbeJobCondition == JobCondition.Succeeded && state.ProbeJobEffects == 1,
                () => $"Expected one effect and successful completion, observed {state.ProbeJobEffects} effects and {state.LastProbeJobCondition}.", 10f);
            context.Set(game);
        }

        [Then("RimKit verifies the job effect after reload")]
        public void VerifyReload(PickleContext context)
        {
            Game game = Current.Game;
            bool newGame = !ReferenceEquals(game, context.Get<Game>());
            int effects = game.GetComponent<ProbeState>().ProbeJobEffects;
            context.Assert(newGame && effects == 1, "Expected the completed job effect exactly once in a new Game after reload.");
            ProbeSteps.WriteSaveReport(SaveName, ScenarioName,
                ProbeSteps.Assertion.Compare("new_game_after_reload", true, newGame),
                ProbeSteps.Assertion.Compare("probe_job_effects", 1, effects));
        }
    }

    public sealed class ProbeJobDriver : JobDriver
    {
        public override bool TryMakePreToilReservations(bool errorOnFailed) => true;

        protected override IEnumerable<Toil> MakeNewToils()
        {
            AddFinishAction(condition => Current.Game.GetComponent<ProbeState>().LastProbeJobCondition = condition);
            yield return Toils_General.Wait(90);
            yield return Toils_General.Do(() => Current.Game.GetComponent<ProbeState>().ProbeJobEffects++);
        }
    }
}
