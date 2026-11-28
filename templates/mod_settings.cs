// Settings window. Needs the Mod subclass in the mod's assembly; saved automatically.
using UnityEngine;
using Verse;

namespace MyMod
{
    public class MySettings : ModSettings
    {
        public float multiplier = 1f;
        public override void ExposeData()
        {
            Scribe_Values.Look(ref multiplier, "multiplier", 1f);
            base.ExposeData();
        }
    }

    public class MyMod : Mod
    {
        public static MySettings Settings;
        public MyMod(ModContentPack content) : base(content) { Settings = GetSettings<MySettings>(); }

        public override void DoSettingsWindowContents(Rect inRect)
        {
            var l = new Listing_Standard();
            l.Begin(inRect);
            Settings.multiplier = l.SliderLabeled("Multiplier: " + Settings.multiplier.ToString("F2"), Settings.multiplier, 0.1f, 5f);
            l.End();
        }

        public override string SettingsCategory() { return "My Mod"; }
    }
}
