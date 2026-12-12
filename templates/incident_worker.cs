// IncidentWorker: the storyteller (or dev mode) fires it through an IncidentDef whose
// workerClass names this class (def_incident.xml). Look up before changing:
//   rimkit find RimWorld.IncidentWorker --all   (CanFireNowSub, TryExecuteWorker, SendStandardLetter)
// Dev mode: Debug actions -> Incidents -> Execute incident -> MyMod_Report.
using RimWorld;
using Verse;

namespace MyMod
{
    public class IncidentWorker_Report : IncidentWorker
    {
        // false = the storyteller skips the incident now; keep it cheap, it runs often.
        protected override bool CanFireNowSub(IncidentParms parms)
        {
            Map map = parms.target as Map;
            return map != null && base.CanFireNowSub(parms) && map.mapPawns.FreeColonistsSpawnedCount > 0;
        }

        // Return true only when the incident really happened; false lets the storyteller retry.
        protected override bool TryExecuteWorker(IncidentParms parms)
        {
            Map map = parms.target as Map;
            if (!CanFireNowSub(parms))
                return false;
            int colonists = map.mapPawns.FreeColonistsSpawnedCount;
            // letterLabel/letterText/letterDef come from the IncidentDef.
            SendStandardLetter(def.letterLabel, def.letterText + "\n\nColonists: " + colonists,
                               def.letterDef ?? LetterDefOf.NeutralEvent, parms, LookTargets.Invalid);
            return true;
        }
    }
}
