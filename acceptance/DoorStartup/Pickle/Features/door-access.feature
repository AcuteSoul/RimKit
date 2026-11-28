Feature: PrisonerDoorsAlways door access
  Scenario: Prisoner door access survives save and reload
    Given the save "test-colony" is loaded
    And a roofed passage with a work-enabled prisoner and a colonist
    Then the prisoner crosses the door
    When I toggle the prisoner door lock
    Then the prisoner is denied at the door
    And the colonist crosses the door
    When I save and reload as "rimkit-door-locked"
    Then the prisoner is denied at the door
    And the colonist crosses the door
