// Pair with job-defs. Add <li Class="MyMod.CompProperties_Inspect"/> under
// comps on eligible buildings only. Your event or schedule must call Request().
using System.Collections.Generic;
using RimWorld;
using Verse;
using Verse.AI;

namespace MyMod
{
    public class CompProperties_Inspect : CompProperties
    {
        public CompProperties_Inspect() { compClass = typeof(CompInspect); }
    }

    public class CompInspect : ThingComp
    {
        private bool pending;
        public bool Pending => pending;
        public void Request() { pending = true; }
        public void Complete() { pending = false; }

        public override void PostExposeData()
        {
            base.PostExposeData();
            Scribe_Values.Look(ref pending, "inspectionPending", false);
        }
    }

    public class JobDriver_Inspect : JobDriver
    {
        private const TargetIndex Target = TargetIndex.A;
        private Thing Building => job.GetTarget(Target).Thing;

        public override bool TryMakePreToilReservations(bool errorOnFailed)
        {
            return WorkGiver_Inspect.Due(pawn, Building)
                && pawn.Reserve(job.GetTarget(Target), job, 1, -1, null, errorOnFailed);
        }

        protected override IEnumerable<Toil> MakeNewToils()
        {
            this.FailOnDespawnedNullOrForbidden(Target);
            this.FailOn(() => !WorkGiver_Inspect.Due(pawn, Building));
            yield return Toils_Goto.GotoThing(Target, PathEndMode.Touch);
            yield return Toils_General.Wait(120).WithProgressBarToilDelay(Target);
            // Never consume the request on cancellation or in a cleanup action.
            yield return Toils_General.Do(() => Building.TryGetComp<CompInspect>().Complete());
        }
    }

    public class WorkGiver_Inspect : WorkGiver_Scanner
    {
        public override ThingRequest PotentialWorkThingRequest => ThingRequest.ForGroup(ThingRequestGroup.BuildingArtificial);
        public override PathEndMode PathEndMode => PathEndMode.Touch;

        public static bool Due(Pawn pawn, Thing t)
        {
            return t != null && t.Spawned && t.Faction == pawn.Faction && !t.IsForbidden(pawn)
                && t.TryGetComp<CompInspect>()?.Pending == true;
        }

        public override bool HasJobOnThing(Pawn pawn, Thing t, bool forced = false)
        {
            return Due(pawn, t) && pawn.CanReserve(t, 1, -1, null, forced);
        }

        public override Job JobOnThing(Pawn pawn, Thing t, bool forced = false)
        {
            if (!HasJobOnThing(pawn, t, forced)) return null;
            return JobMaker.MakeJob(DefDatabase<JobDef>.GetNamed("MyMod_Inspect"), t);
        }
    }
}
