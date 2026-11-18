"""Support for Vantage keypad button entities."""

from aiovantage.controllers import Controller
from aiovantage.objects import Button

from homeassistant.components.button import ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .config_entry import VantageConfigEntry
from .const import LOGGER
from .entity import (
    VantageKeypadButtonEntity,
    add_keypad_button_entities_from_controller,
)

# Let aiovantage queue requests to the controller.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: VantageConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up one command entity for each eligible keypad button."""
    add_keypad_button_entities_from_controller(
        entry, async_add_entities, VantageButtonEntity
    )


class VantageButtonEntity(  # pyright: ignore[reportIncompatibleVariableOverride]
    VantageKeypadButtonEntity, ButtonEntity
):
    """Button entity that triggers the Vantage programming bound to a keypad key."""

    def __init__(
        self,
        entry: VantageConfigEntry,
        controller: Controller[Button],
        obj: Button,
    ) -> None:
        """Initialize the button command entity on its keypad device."""
        super().__init__(entry, controller, obj)

    async def async_press(self) -> None:
        """Emulate a tap so Vantage runs the keypad button's bound programming."""
        try:
            await self.async_request_call(self.obj.press_and_release())
        except Exception:
            # Keep the originating exception visible to HA while adding keypad context.
            LOGGER.exception(
                "Failed to press Vantage keypad button %s on keypad %s",
                self.obj.vid,
                self.parent_obj.vid if self.parent_obj else "unknown",
            )
            raise
