Feature: Capture loaded RimWorld 1.6 Defs
  Scenario: RimKit captures a runtime Def snapshot
    Given the save "test-colony" is loaded
    Then RimKit snapshots loaded Defs "ThingDef/Door,ThingDef/Steel,ThingDef/Battery,JobDef/Goto,JobDef/RimKit_RuntimeProbeWait"
