// Harmony 2.x Postfix. Verify target first: rwfind Pawn.Kill  (signature must match exactly).
using HarmonyLib;
using Verse;

namespace MyMod
{
    [StaticConstructorOnStartup]
    public static class Startup
    {
        static Startup() { new Harmony("author.mymod").PatchAll(); }
    }

    [HarmonyPatch(typeof(Pawn), nameof(Pawn.Kill))]
    public static class Pawn_Kill_Patch
    {
        // __instance = the Pawn. Parameter names must match the original method if you use them.
        public static void Postfix(Pawn __instance)
        {
            Log.Message("[MyMod] died: " + __instance.LabelShort);
        }
    }
}
