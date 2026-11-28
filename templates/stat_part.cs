// StatPart: modifies a stat. XML: <StatDef><parts><li Class="MyMod.StatPart_GoldBonus"/></parts></StatDef> (via patch)
// Look up: rwfind StatPart / rwfind StatRequest
using RimWorld;
using Verse;

namespace MyMod
{
    public class StatPart_GoldBonus : StatPart
    {
        public override void TransformValue(StatRequest req, ref float val)
        {
            if (req.HasThing && req.Thing.Stuff == ThingDefOf.Gold) val *= 1.1f;
        }

        public override string ExplanationPart(StatRequest req)
        {
            return (req.HasThing && req.Thing.Stuff == ThingDefOf.Gold) ? "Gold: x1.1" : null;
        }
    }
}
