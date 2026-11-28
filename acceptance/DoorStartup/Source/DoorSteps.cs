using System.Linq;
using RimWorks.Pickle;
using Verse;

namespace RimKit.Acceptance
{
    [PickleSteps]
    public class DoorSteps
    {
        [Then("def {string} has comp {string}")]
        public void DefHasComp(PickleContext context, string defName, string compType)
        {
            ThingDef def = DefDatabase<ThingDef>.GetNamedSilentFail(defName);
            bool found = def?.comps?.Any(comp => comp.compClass?.FullName == compType) == true;
            context.Assert(found, $"Expected active ThingDef '{defName}' to have comp '{compType}'.");
        }
    }
}
