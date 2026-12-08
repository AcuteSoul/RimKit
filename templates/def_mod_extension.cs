// DefModExtension: extra fields on any Def without subclassing it. XML: patch_mod_extension.xml.
// Read it: def.GetModExtension<MyMod.MyExtension>() (null when the Def has none). Look up: rimkit find DefModExtension
using Verse;

namespace MyMod
{
    public class MyExtension : DefModExtension
    {
        public float bonus = 1f;
        public bool special;
    }

    public static class MyExtensionUse
    {
        public static float BonusOf(Def def)
        {
            MyExtension extension = def.GetModExtension<MyExtension>();
            return extension?.bonus ?? 1f;
        }
    }
}
