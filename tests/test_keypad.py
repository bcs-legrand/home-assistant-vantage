"""Tests for Vantage keypad device and entity registration."""

from dataclasses import replace
from unittest.mock import patch

from aiovantage import Vantage
from aiovantage.events import ObjectAdded, ObjectDeleted, ObjectUpdated
from aiovantage.objects import Button, Parent
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.components.button import DOMAIN as BUTTON_DOMAIN, SERVICE_PRESS
from homeassistant.components.event import DOMAIN as EVENT_DOMAIN
from homeassistant.const import ATTR_ENTITY_ID
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from custom_components.vantage.const import DOMAIN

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
