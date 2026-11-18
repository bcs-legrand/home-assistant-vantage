"""Support for physical Vantage keypad button events."""

from typing import override

from aiovantage.controllers import Controller
from aiovantage.events import ObjectUpdated
from aiovantage.objects import Button

from homeassistant.components.event import EventDeviceClass, EventEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .config_entry import VantageConfigEntry
from .entity import (
    VantageKeypadButtonEntity,
    add_keypad_button_entities_from_controller,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VantageConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up one physical-action event entity for each keypad button."""
    add_keypad_button_entities_from_controller(
        entry, async_add_entities, VantageButtonEventEntity
    )


class VantageButtonEventEntity(  # pyright: ignore[reportIncompatibleVariableOverride]
    VantageKeypadButtonEntity, EventEntity
):
    """Event entity describing physical press and release changes from Vantage."""

    _attr_device_class = EventDeviceClass.BUTTON
    _attr_event_types = ["press", "release"]

    def __init__(
        self,
        entry: VantageConfigEntry,
        controller: Controller[Button],
        obj: Button,
    ) -> None:
        """Initialize the physical event entity on its keypad device."""
        super().__init__(entry, controller, obj)

    @override
    def _on_object_updated(self, event: ObjectUpdated[Button]) -> None:
        if event.obj is self.obj and "state" in event.attrs_changed:
            # Publish only genuine state changes; legacy bus events remain separate.
            self._trigger_event("press" if self.obj.is_down else "release")

        super()._on_object_updated(event)
