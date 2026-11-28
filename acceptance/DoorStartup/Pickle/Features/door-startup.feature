Feature: PrisonerDoorsAlways startup
  Scenario: Door patch is loaded
    Given mod "local.prisonerdoorsalways" is loaded
    Then def "Door" of type "ThingDef" exists
    And def "Door" has comp "PrisonerDoorsAlways.CompPrisonerDoor"
