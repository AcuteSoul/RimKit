Feature: Verify a RimWorld 1.6 job and its persisted effect
  Scenario: RimKit verifies job interruption completion and persistence
    Given the save "test-colony" is loaded
    Then a spawned "Battery" has the instantiated component "RimWorld.CompPowerBattery"
    And loaded job "RimKit_RuntimeProbeWait" uses driver "RimKit.Acceptance.ProbeJobDriver"
    When RimKit interrupts its probe job and then runs it to completion
    And I save and reload as "rimkit-runtime-behavior"
    Then RimKit verifies the job effect after reload
