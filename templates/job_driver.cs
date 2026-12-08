// JobDriver + WorkGiver_Scanner. XML: def_job_workgiver.xml (JobDef driverClass, WorkGiverDef giverClass).
// Look up: rimkit find JobDriver, rimkit find WorkGiver_Scanner, rimkit find Toils_General
// A job that fails at once is reissued every tick: keep HasJobOnThing and the toils' fail conditions in step.
using System.Collections.Generic;
using RimWorld;
using Verse;
using Verse.AI;

namespace MyMod
{
    public class JobDriver_Inspect : JobDriver
    {
        private const TargetIndex Target = TargetIndex.A;

        public override bool TryMakePreToilReservations(bool errorOnFailed)
        {
            return pawn.Reserve(job.GetTarget(Target), job, 1, -1, null, errorOnFailed);
        }

        protected override IEnumerable<Toil> MakeNewToils()
        {
            this.FailOnDespawnedNullOrForbidden(Target);
            yield return Toils_Goto.GotoThing(Target, PathEndMode.Touch);
            yield return Toils_General.Wait(120).WithProgressBarToilDelay(Target);
        }
    }

    public class WorkGiver_Inspect : WorkGiver_Scanner
    {
        public override ThingRequest PotentialWorkThingRequest => ThingRequest.ForGroup(ThingRequestGroup.BuildingArtificial);
        public override PathEndMode PathEndMode => PathEndMode.Touch;

        public override bool HasJobOnThing(Pawn pawn, Thing t, bool forced = false)
        {
            return t.Faction == pawn.Faction && pawn.CanReserve(t, 1, -1, null, forced);
        }

        public override Job JobOnThing(Pawn pawn, Thing t, bool forced = false)
        {
            return JobMaker.MakeJob(DefDatabase<JobDef>.GetNamed("MyMod_Inspect"), t);
        }
    }
}
