// HediffComp + HediffCompProperties. XML: <comps><li Class="MyMod.HediffCompProperties_Mark"><message>…</message></li></comps>
// The HediffDef needs <hediffClass>HediffWithComps</hediffClass>. Look up hooks: rimkit find HediffComp
// Prefer events (added/removed) to ticking; for periodic work look up the tick hook of 1.6 first.
using RimWorld;
using Verse;

namespace MyMod
{
    public class HediffCompProperties_Mark : HediffCompProperties
    {
        public string message = "marked";
        public HediffCompProperties_Mark() { compClass = typeof(HediffComp_Mark); }
    }

    public class HediffComp_Mark : HediffComp
    {
        private int timesAdded;
        public HediffCompProperties_Mark Props => (HediffCompProperties_Mark)props;

        public override void CompPostPostAdd(DamageInfo? dinfo)
        {
            base.CompPostPostAdd(dinfo);
            timesAdded++;
            Messages.Message(Pawn.LabelShort + ": " + Props.message, Pawn, MessageTypeDefOf.NeutralEvent, false);
        }

        public override void CompExposeData()
        {
            base.CompExposeData();
            Scribe_Values.Look(ref timesAdded, "markTimesAdded", 0);
        }
    }
}
