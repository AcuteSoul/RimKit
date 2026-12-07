Feature: Observe RimWorld 1.6 state
  Scenario: RimKit observes live game state
    Given the save "test-colony" is loaded
    Then RimKit observes advancing ticks and stack limit 1 for "Door"
