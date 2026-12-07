Feature: Verify RimWorld 1.6 save and reload
  Scenario: RimKit verifies persisted game state
    Given the save "test-colony" is loaded
    And RimKit records a value in the game component
    When I save and reload as "rimkit-runtime-probe"
    Then RimKit verifies the saved game component after reload
