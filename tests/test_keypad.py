"""Tests for Vantage keypad device and entity registration."""

from dataclasses import replace
from unittest.mock import Mock, patch

from aiovantage import Vantage
from aiovantage.events import ObjectAdded, ObjectDeleted, ObjectUpdated, StatusReceived
from aiovantage.objects import Button, Parent
import pytest
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
)

from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.components.event import DOMAIN as EVENT_DOMAIN
from homeassistant.components.event.trigger import EventReceivedTrigger
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.trigger import TriggerConfig

from custom_components.vantage.const import (
    DOMAIN,
    EVENT_BUTTON_PRESSED,
    EVENT_BUTTON_RELEASED,
)

from . import setup_integration

pytestmark = pytest.mark.usefixtures("entity_registry_enabled_by_default")


def _keypad_entity(
    registry: er.EntityRegistry, entry_id: str, domain: str, button_id: int
) -> er.RegistryEntry:
    """Find one platform's entity entry for a Vantage button ID."""
    matches = [
        entity
        for entity in er.async_entries_for_config_entry(registry, entry_id)
        if entity.domain == domain and entity.unique_id == str(button_id)
    ]
    assert len(matches) == 1
    return matches[0]


async def test_keypad_owns_button_and_event_entities(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_vantage: Vantage,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Both keypad capabilities share the station device and remain usable."""
    await setup_integration(hass, mock_config_entry)

    keypad = device_registry.async_get_device_by_identifier(
        (DOMAIN, "4"), mock_config_entry.entry_id
    )
    button_entity = _keypad_entity(
        entity_registry, mock_config_entry.entry_id, BUTTON_DOMAIN, 61
    )
    event_entity = _keypad_entity(
        entity_registry, mock_config_entry.entry_id, EVENT_DOMAIN, 61
    )

    # One station device owns both entity domains for the same physical button.
    assert keypad
    assert keypad.serial_number == "87654321"
    assert button_entity.device_id == keypad.id
    assert event_entity.device_id == keypad.id
    assert button_entity.entity_id.endswith("kitchen_button")
    assert event_entity.entity_id.endswith("kitchen_button")
    button_state = hass.states.get(button_entity.entity_id)
    event_state = hass.states.get(event_entity.entity_id)
    assert button_state and event_state
    assert button_state.attributes["friendly_name"] == "Kitchen Keypad All On"
    assert event_state.attributes["friendly_name"] == "Kitchen Keypad All On"

    # Incoming controller state drives the event entity's advertised event type.
    button = mock_vantage.buttons[61]
    button.state = Button.State.Down
    mock_vantage.buttons.emit(ObjectUpdated(button, ["state"]))
    await hass.async_block_till_done()
    assert hass.states.get(event_entity.entity_id).attributes["event_type"] == "press"

    button.state = Button.State.Up
    mock_vantage.buttons.emit(ObjectUpdated(button, ["state"]))
    await hass.async_block_till_done()
    assert hass.states.get(event_entity.entity_id).attributes["event_type"] == "release"

    # The outgoing HA button command emulates a tap through aiovantage.
    with patch.object(button, "press_and_release") as press_and_release:
        await hass.services.async_call(
            BUTTON_DOMAIN,
            SERVICE_PRESS,
            {ATTR_ENTITY_ID: button_entity.entity_id},
            blocking=True,
        )
    press_and_release.assert_awaited_once()


@pytest.mark.parametrize(
    ("name", "text1", "text2", "expected_name", "expected_id"),
    [
        ("Kitchen Button", "All", "On", "All On", "kitchen_button"),
        ("Kitchen Button", "All ", "On", "All On", "kitchen_button"),
        ("Kitchen Button", "All", " On", "All On", "kitchen_button"),
        ("Kitchen Button", "All", "", "All", "kitchen_button"),
        ("Kitchen Button", "", "On", "On", "kitchen_button"),
        ("Kitchen Button", "", "", "Kitchen Button", "kitchen_button"),
        ("Kitchen Button", " ", "On", "On", "kitchen_button"),
        ("Kitchen Button", "", " ", "Kitchen Button", "kitchen_button"),
        ("", "All", "On", "All On", "all_on"),
    ],
)
async def test_keypad_button_names(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    mock_vantage: Vantage,
    mock_config_entry: MockConfigEntry,
    name: str,
    text1: str,
    text2: str,
    expected_name: str,
    expected_id: str,
) -> None:
    """Use engraving for display and the Vantage name for the entity ID."""
    button = mock_vantage.buttons[61]
    button.name = name
    button.text1 = text1
    button.text2 = text2
    await setup_integration(hass, mock_config_entry)

    for domain in (BUTTON_DOMAIN, EVENT_DOMAIN):
        entity = _keypad_entity(entity_registry, mock_config_entry.entry_id, domain, 61)
        state = hass.states.get(entity.entity_id)
        assert state
        assert state.attributes["friendly_name"] == f"Kitchen Keypad {expected_name}"
        assert entity.entity_id.endswith(f"_{expected_id}")


async def test_keypad_status_events_include_discoverable_metadata(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_vantage: Vantage,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Real status handling updates only the matching entity and legacy event."""
    # A second button on the same station verifies that button identity is specific.
    second = replace(
        mock_vantage.buttons[61],
        vid=62,
        name="Second Button",
        parent=Parent(vid=4, position=2),
        text1="Off",
        text2="",
    )
    mock_vantage.buttons._objects[62] = second
    await setup_integration(hass, mock_config_entry)

    keypad = device_registry.async_get_device_by_identifier(
        (DOMAIN, "4"), mock_config_entry.entry_id
    )
    first = _keypad_entity(
        entity_registry, mock_config_entry.entry_id, EVENT_DOMAIN, 61
    )
    other = _keypad_entity(
        entity_registry, mock_config_entry.entry_id, EVENT_DOMAIN, 62
    )
    assert keypad and first.device_id == other.device_id == keypad.id
    assert first.unique_id == "61" and other.unique_id == "62"
    assert first.capabilities["event_types"] == ["press", "release"]
    assert other.capabilities["event_types"] == ["press", "release"]

    # Metadata is available for discovery before a button has ever been pressed.
    state = hass.states.get(first.entity_id)
    other_before = hass.states.get(other.entity_id)
    assert state and other_before
    metadata = {
        "button_id": 61,
        "button_name": "Kitchen Button",
        "button_position": 1,
        "button_text1": "All",
        "button_text2": "On",
        "station_id": 4,
        "station_name": "Kitchen Keypad",
    }
    assert {key: state.attributes[key] for key in metadata} == metadata
    assert other_before.attributes["button_id"] == 62
    assert other_before.attributes["button_position"] == 2
    assert other_before.attributes["button_text1"] == "Off"

    # Use HA's event trigger so only presses of the selected entity run an action.
    action = Mock()
    trigger = EventReceivedTrigger(
        hass,
        TriggerConfig(
            key="event.received",
            target={"entity_id": first.entity_id},
            options={"event_type": ["press"]},
        ),
    )
    unsubscribe = await trigger.async_attach_runner(action)

    # The same Vantage status must reach both modern and legacy consumers.
    pressed = async_capture_events(hass, EVENT_BUTTON_PRESSED)
    released = async_capture_events(hass, EVENT_BUTTON_RELEASED)
    mock_vantage.buttons._handle_status_event(StatusReceived("BTN", 61, ["PRESS"]))
    await hass.async_block_till_done()
    down = hass.states.get(first.entity_id)
    assert down and down.state != state.state
    assert down.attributes["event_type"] == "press"
    assert {key: down.attributes[key] for key in metadata} == metadata
    assert [event.data for event in pressed] == [metadata]
    assert hass.states.get(other.entity_id) == other_before
    assert action.call_count == 1

    # A duplicate status is suppressed by aiovantage, rather than faking a new press.
    mock_vantage.buttons._handle_status_event(StatusReceived("BTN", 61, ["PRESS"]))
    await hass.async_block_till_done()
    assert hass.states.get(first.entity_id) == down
    assert len(pressed) == 1
    assert action.call_count == 1

    mock_vantage.buttons._handle_status_event(StatusReceived("BTN", 61, ["RELEASE"]))
    await hass.async_block_till_done()
    up = hass.states.get(first.entity_id)
    assert up and up.state != down.state
    assert up.attributes["event_type"] == "release"
    assert [event.data for event in released] == [metadata]
    assert hass.states.get(other.entity_id) == other_before
    assert action.call_count == 1

    # A different button on the same station cannot trigger the first button.
    mock_vantage.buttons._handle_status_event(StatusReceived("BTN", 62, ["PRESS"]))
    await hass.async_block_till_done()
    assert action.call_count == 1
    unsubscribe()


async def test_keypad_metadata_updates_do_not_create_button_events(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    mock_vantage: Vantage,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Configuration changes update metadata without changing the event timestamp."""
    await setup_integration(hass, mock_config_entry)
    entity = _keypad_entity(
        entity_registry, mock_config_entry.entry_id, EVENT_DOMAIN, 61
    )
    original_entity_id = entity.entity_id
    # Metadata-only state writes must not activate HA's event trigger.
    action = Mock()
    trigger = EventReceivedTrigger(
        hass,
        TriggerConfig(
            key="event.received",
            target={"entity_id": entity.entity_id},
            options={"event_type": ["press"]},
        ),
    )
    unsubscribe = await trigger.async_attach_runner(action)
    mock_vantage.buttons._handle_status_event(StatusReceived("BTN", 61, ["PRESS"]))
    await hass.async_block_till_done()
    assert action.call_count == 1
    previous = hass.states.get(entity.entity_id)
    assert previous
    pressed = async_capture_events(hass, EVENT_BUTTON_PRESSED)
    released = async_capture_events(hass, EVENT_BUTTON_RELEASED)

    # Configuration refreshes update labels and parent position in place.
    button = mock_vantage.buttons[61]
    button.name = "Renamed Button"
    button.text1 = "New"
    button.text2 = "Label"
    button.parent = Parent(vid=4, position=3)
    mock_vantage.buttons.emit(
        ObjectUpdated(button, ["name", "text1", "text2", "parent"])
    )
    station = mock_vantage.stations[4]
    station.name = "Renamed Keypad"
    mock_vantage.stations.emit(ObjectUpdated(station, ["name"]))
    await hass.async_block_till_done()

    updated = hass.states.get(entity.entity_id)
    assert updated and updated.state == previous.state
    assert updated.attributes["event_type"] == "press"
    assert updated.attributes["button_name"] == "Renamed Button"
    assert updated.attributes["button_position"] == 3
    assert updated.attributes["button_text1"] == "New"
    assert updated.attributes["station_name"] == "Renamed Keypad"
    assert updated.attributes["friendly_name"].endswith(" New Label")
    assert entity.entity_id == original_entity_id
    assert not pressed and not released
    assert action.call_count == 1

    button.text2 = "Scene"
    mock_vantage.buttons.emit(ObjectUpdated(button, ["text2"]))
    await hass.async_block_till_done()
    updated = hass.states.get(entity.entity_id)
    assert updated and updated.state == previous.state
    assert updated.attributes["friendly_name"].endswith(" New Scene")
    button_entity = _keypad_entity(
        entity_registry, mock_config_entry.entry_id, BUTTON_DOMAIN, 61
    )
    button_state = hass.states.get(button_entity.entity_id)
    assert button_state and button_state.attributes["friendly_name"].endswith(
        " New Scene"
    )
    assert action.call_count == 1

    # An unknown state is not a physical release and must not invent an event.
    button.state = None
    mock_vantage.buttons.emit(ObjectUpdated(button, ["state"]))
    await hass.async_block_till_done()
    assert hass.states.get(entity.entity_id).state == previous.state
    assert action.call_count == 1
    unsubscribe()


async def test_buttons_without_keypad_parent_are_not_exposed(
    hass: HomeAssistant,
    entity_registry: er.EntityRegistry,
    mock_vantage: Vantage,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Buttons attached to non-keypad objects do not create button/event entities."""
    await setup_integration(hass, mock_config_entry)
    unrelated = replace(
        mock_vantage.buttons[61],
        vid=62,
        name="Module Button",
        parent=Parent(vid=3, position=1),
    )

    # Dynamic additions use the same keypad-parent filter as initial discovery.
    mock_vantage.buttons.emit(ObjectAdded(unrelated))
    await hass.async_block_till_done()
    assert not any(
        entity.unique_id == "62"
        for entity in er.async_entries_for_config_entry(
            entity_registry, mock_config_entry.entry_id
        )
    )


async def test_removing_keypad_removes_its_entities_and_device(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_vantage: Vantage,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Deleting a keypad cannot leave its registered controls or triggers orphaned."""
    await setup_integration(hass, mock_config_entry)
    keypad = device_registry.async_get_device_by_identifier(
        (DOMAIN, "4"), mock_config_entry.entry_id
    )
    assert keypad
    _keypad_entity(entity_registry, mock_config_entry.entry_id, BUTTON_DOMAIN, 61)
    _keypad_entity(entity_registry, mock_config_entry.entry_id, EVENT_DOMAIN, 61)

    # Device removal cleans child entity registry entries before deleting the device.
    mock_vantage.stations.emit(ObjectDeleted(mock_vantage.stations[4]))
    await hass.async_block_till_done()
    assert device_registry.async_get(keypad.id) is None
    assert not any(
        entity.unique_id == "61" and entity.domain in {BUTTON_DOMAIN, EVENT_DOMAIN}
        for entity in er.async_entries_for_config_entry(
            entity_registry, mock_config_entry.entry_id
        )
    )


async def test_station_added_and_updated_registers_keypad_device(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    mock_vantage: Vantage,
    mock_config_entry: MockConfigEntry,
) -> None:
    """New or renamed keypad stations update their single stable device record."""
    await setup_integration(hass, mock_config_entry)
    new_keypad = replace(
        mock_vantage.stations[4],
        vid=6,
        name="Hall Keypad",
        serial_number="12345678",
    )

    # Vantage controller events create and refresh the keypad's VID-keyed device.
    mock_vantage.stations.emit(ObjectAdded(new_keypad))
    await hass.async_block_till_done()
    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, "6"), mock_config_entry.entry_id
    )
    assert device
    assert device.name == "Hall Keypad"
    assert device.serial_number == "12345678"

    new_keypad.d_name = "Upstairs Hall Keypad"
    mock_vantage.stations.emit(ObjectUpdated(new_keypad, ["d_name"]))
    await hass.async_block_till_done()
    device = device_registry.async_get_device_by_identifier(
        (DOMAIN, "6"), mock_config_entry.entry_id
    )
    assert device
    assert device.name == "Upstairs Hall Keypad"


async def test_button_discovered_before_keypad_is_added_after_station(
    hass: HomeAssistant,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
    mock_vantage: Vantage,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A parallel config refresh cannot permanently miss a keypad button."""
    await setup_integration(hass, mock_config_entry)
    new_keypad = replace(
        mock_vantage.stations[4],
        vid=6,
        name="Hall Keypad",
        serial_number="12345678",
    )
    new_button = replace(
        mock_vantage.buttons[61],
        vid=62,
        name="Hall Button",
        parent=Parent(vid=6, position=1),
    )

    # aiovantage can emit the Button before its Station because controllers refresh concurrently.
    mock_vantage.buttons._objects[62] = new_button
    mock_vantage.buttons.emit(ObjectAdded(new_button))
    await hass.async_block_till_done()
    assert not any(
        entity.unique_id == "62"
        for entity in er.async_entries_for_config_entry(
            entity_registry, mock_config_entry.entry_id
        )
    )

    # The Station-added listener retries its buttons after the parent becomes available.
    mock_vantage.stations._objects[6] = new_keypad
    mock_vantage.stations.emit(ObjectAdded(new_keypad))
    await hass.async_block_till_done()
    keypad = device_registry.async_get_device_by_identifier(
        (DOMAIN, "6"), mock_config_entry.entry_id
    )
    assert keypad
    assert (
        _keypad_entity(
            entity_registry, mock_config_entry.entry_id, BUTTON_DOMAIN, 62
        ).device_id
        == keypad.id
    )
    assert (
        _keypad_entity(
            entity_registry, mock_config_entry.entry_id, EVENT_DOMAIN, 62
        ).device_id
        == keypad.id
    )
