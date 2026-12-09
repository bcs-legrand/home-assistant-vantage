"""Support for physical Vantage keypad button events."""

from typing import override

from aiovantage.controllers import Controller
from aiovantage.events import ObjectUpdated
from aiovantage.objects import Button, StationObject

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
    _attr_entity_registry_visible_default = False

    # These discovery details are useful to consumers but need not fill HA history.
    _unrecorded_attributes = frozenset(
        {
            "button_id",
            "button_name",
            "button_position",
            "button_text1",
            "button_text2",
            "station_id",
            "station_name",
        }
    )

    def __init__(
        self,
        entry: VantageConfigEntry,
        controller: Controller[Button],
        obj: Button,
    ) -> None:
        """Initialize the physical event entity on its keypad device."""
        super().__init__(entry, controller, obj)

    @property
    @override
    def extra_state_attributes(self) -> dict[str, int | str]:
        """Expose current button details even before the first event arrives."""
        # A keypad device can contain several buttons, so device info alone cannot
        # describe each button's position and labels.
        return {
            "button_id": self.obj.vid,
            "button_name": self.obj.name,
            "button_position": self.obj.parent.position,
            "button_text1": self.obj.text1,
            "button_text2": self.obj.text2,
            "station_id": self.parent_obj.vid,
            "station_name": self.parent_obj.name,
        }

    @override
    async def async_added_to_hass(self) -> None:
        """Keep the parent station name current while the entity is active."""
        await super().async_added_to_hass()
        # Button updates are handled by the base class; station renames arrive
        # on a different controller and need their own removable subscription.
        self.async_on_remove(
            self.client.stations.subscribe(ObjectUpdated, self._on_station_updated)
        )

    def _on_station_updated(self, event: ObjectUpdated[StationObject]) -> None:
        """Refresh metadata without producing a new button event."""
        if event.obj is self.parent_obj and "name" in event.attrs_changed:
            self.async_write_ha_state()

    @override
    def _on_object_updated(self, event: ObjectUpdated[Button]) -> None:
        # The controller reports changed properties; unknown states are not releases.
        if event.obj is self.obj and "state" in event.attrs_changed:
            if self.obj.state == Button.State.Down:
                self._trigger_event("press")
            elif self.obj.state == Button.State.Up:
                self._trigger_event("release")

        # The base class publishes the resulting timestamp and refreshed metadata.
        super()._on_object_updated(event)
