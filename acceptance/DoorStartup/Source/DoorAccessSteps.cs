using System.Linq;
using System.Threading.Tasks;
using PrisonerWorkManager;
using RimWorld;
using RimWorks.Pickle;
using Verse;
using Verse.AI;

namespace RimKit.Acceptance
{
    [PickleSteps]
    public class DoorAccessSteps
    {
        // Store identities, since the map, buildings and pawns are recreated on reload.
        private sealed class Passage
        {
            public IntVec3 DoorCell;
            public string PrisonerId;
            public string ColonistId;
        }

        [Given("a roofed passage with a work-enabled prisoner and a colonist")]
        public void SetUpPassage(PickleContext context)
        {
            Map map = Find.CurrentMap;
            IntVec3 center = GenRadial.RadialCellsAround(map.Center, 35f, true).First(cell =>
                CellRect.CenteredOn(cell, 9, 5).All(c => c.InBounds(map) && c.Standable(map)
                    && !c.GetThingList(map).Any()));

            ThingDef wallDef = ThingDef.Named("Wall");
            foreach (IntVec3 cell in CellRect.CenteredOn(center, 9, 5))
            {
                map.roofGrid.SetRoof(cell, RoofDefOf.RoofConstructed);
                if (cell != center && (cell.x == center.x || cell.x == center.x - 4
                    || cell.x == center.x + 4 || cell.z == center.z - 2 || cell.z == center.z + 2))
                {
                    SpawnBuilding(wallDef, cell, map);
                }
            }
            var door = (Building_Door)SpawnBuilding(ThingDef.Named("Door"), center, map);
            map.regionAndRoomUpdater.TryRebuildDirtyRegionsAndRooms();
            context.Require(PrisonerDoorSecurityManager.IsInternalColonyDoor(door),
                "PWM must recognize the door between the two enclosed rooms.");

            IntVec3 start = center - IntVec3.East * 2;
            var prisoner = PawnGenerator.GeneratePawn(PawnKindDefOf.Colonist, Faction.OfAncients);
            var colonist = PawnGenerator.GeneratePawn(PawnKindDefOf.Colonist, Faction.OfPlayer);
            GenSpawn.Spawn(prisoner, start, map);
            GenSpawn.Spawn(colonist, start + IntVec3.North, map);
            prisoner.guest.SetGuestStatus(Faction.OfPlayer, GuestStatus.Prisoner);
            PrisonerWorkRecord work = PrisonerWorkGameComponent.Current.GetOrCreateRecord(prisoner);
            work.workEnabled = true;
            work.SetWorkAreaMode(WorkAreaMode.AnywhereReachable);
            context.Set(new Passage { DoorCell = center, PrisonerId = prisoner.ThingID, ColonistId = colonist.ThingID });
        }

        [When("I toggle the prisoner door lock")]
        public void ToggleLock(PickleContext context)
        {
            Building_Door door = context.Get<Passage>().DoorCell.GetDoor(Find.CurrentMap);
            Command_Toggle toggle = LockControl(door);
            context.Assert(!toggle.isActive(), "Prisoner lock is initially off.");
            toggle.toggleAction();
            context.Assert(toggle.isActive(), "The door gizmo enabled the prisoner lock.");
        }

        [Then("the prisoner crosses the door")]
        public Task PrisonerCrosses(PickleContext context) => CheckMovement(context, true, true);

        [Then("the prisoner is denied at the door")]
        public Task PrisonerDenied(PickleContext context) => CheckMovement(context, true, false);

        [Then("the colonist crosses the door")]
        public Task ColonistCrosses(PickleContext context) => CheckMovement(context, false, true);

        private static Thing SpawnBuilding(ThingDef def, IntVec3 cell, Map map)
        {
            Thing building = ThingMaker.MakeThing(def, ThingDefOf.Steel);
            building.SetFaction(Faction.OfPlayer);
            return GenSpawn.Spawn(building, cell, map);
        }

        private static Command_Toggle LockControl(Building_Door door) =>
            door.GetGizmos().OfType<Command_Toggle>()
                .Single(command => command.defaultLabel == "Prisoners: no access");

        private static async Task CheckMovement(PickleContext context, bool isPrisoner, bool allowed)
        {
            Passage passage = context.Get<Passage>();
            Map map = Find.CurrentMap;
            Building_Door door = passage.DoorCell.GetDoor(map);
            Pawn pawn = map.mapPawns.AllPawnsSpawned.Single(p => p.ThingID ==
                (isPrisoner ? passage.PrisonerId : passage.ColonistId));
            IntVec3 start = passage.DoorCell - IntVec3.East * 2;
            IntVec3 end = passage.DoorCell + IntVec3.East * 2;
            context.Require(pawn.IsPrisonerOfColony == isPrisoner && !pawn.Downed && !pawn.InMentalState,
                "The test pawn must be mobile and have the expected prisoner status.");
            if (isPrisoner)
            {
                PrisonerWorkRecord work = PrisonerWorkGameComponent.Current.GetRecord(pawn);
                context.Require(work?.workEnabled == true
                    && work.GetEffectiveWorkAreaMode() == WorkAreaMode.AnywhereReachable,
                    "The prisoner must remain eligible for PWM work on both sides of the door.");
                context.Assert(LockControl(door).isActive() == !allowed,
                    $"Prisoner lock expected {!allowed}.");
            }

            await context.WaitUntil(() => !door.Open, 10f);
            pawn.Position = start;
            pawn.Notify_Teleported();
            context.Assert(door.PawnCanOpen(pawn) == allowed, $"PawnCanOpen expected {allowed}.");
            context.Assert(pawn.CanReach(end, PathEndMode.OnCell, Danger.Deadly) == allowed,
                $"Path through the only door expected {allowed}.");
            if (allowed)
            {
                pawn.jobs.StartJob(JobMaker.MakeJob(JobDefOf.Goto, end), JobCondition.InterruptForced);
                await context.AssertEventually(() => pawn.Position == end,
                    () => $"Pawn needed to walk through the door to {end}, position was {pawn.Position}.", 10f);
            }
        }
    }
}
