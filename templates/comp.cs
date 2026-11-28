// ThingComp + CompProperties. XML: <comps><li Class="MyMod.CompProperties_Pulse"><everyRareTicks>10</everyRareTicks></li></comps>
// Look up hooks: rwfind ThingComp
using RimWorld;
using Verse;

namespace MyMod
{
    public class CompProperties_Pulse : CompProperties
    {
        public int everyRareTicks = 10;
        public CompProperties_Pulse() { compClass = typeof(CompPulse); }
    }

    public class CompPulse : ThingComp
    {
        private int counter;
        public CompProperties_Pulse Props => (CompProperties_Pulse)props;

        public override void CompTickRare()
        {
            if (!parent.Spawned) return;
            counter++;
            if (counter >= Props.everyRareTicks)
            {
                counter = 0;
                Messages.Message("Pulse: " + parent.LabelCap, parent, MessageTypeDefOf.NeutralEvent, false);
            }
        }

        public override void PostExposeData()
        {
            base.PostExposeData();
            Scribe_Values.Look(ref counter, "pulseCounter", 0);
        }
    }
}
