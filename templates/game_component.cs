// GameComponent: one per game, saved with the save file. Constructor taking Game is REQUIRED.
using RimWorld;
using Verse;

namespace MyMod
{
    public class MyGameComponent : GameComponent
    {
        private int lastFiredTick;

        public MyGameComponent(Game game) { }

        public override void GameComponentTick()
        {
            int now = Find.TickManager.TicksGame;
            if (now - lastFiredTick < 60000) return;
            lastFiredTick = now;
            Map map = Find.CurrentMap;
            if (map == null) return;
            Messages.Message("Colonists: " + map.mapPawns.FreeColonistsCount, MessageTypeDefOf.NeutralEvent, false);
        }

        public override void ExposeData()
        {
            Scribe_Values.Look(ref lastFiredTick, "lastFiredTick", 0);
        }
    }
}
