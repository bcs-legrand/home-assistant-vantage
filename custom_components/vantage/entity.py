"""Support for generic Vantage entities."""

from collections.abc import Awaitable, Callable, Iterable
from typing import override

from aiovantage import Vantage
from aiovantage.controllers import Controller
from aiovantage.errors import (
    ClientError,
    InvalidObjectError,
    LoginFailedError,
    LoginRequiredError,
)
from aiovantage.events import ObjectAdded, ObjectDeleted, ObjectUpdated
from aiovantage.objects import Button, GMem, Keypad, StationObject, SystemObject

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import DeviceInfo, Entity
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .config_entry import VantageConfigEntry
from .const import DOMAIN, LOGGER
from .device import async_get_vantage_device, vantage_device_info, via_device_info


def add_entities_from_controller[T: SystemObject](
    entry: VantageConfigEntry,
    async_add_entities: AddEntitiesCallback,
    entity_cls: type["VantageEntity[T]"],
    controller: Controller[T],
    filter: Callable[[T], bool] | None = None,
) -> None:
    """Add entities to HA from a Vantage controller."""

    def add_entities(objects: Iterable[T]) -> None:
        async_add_entities(
            entity_cls(entry, controller, obj)
            for obj in objects
            if filter is None or filter(obj)
        )

    # Add entities for all objects currently known by this controller
    add_entities(controller)

    # Add entities for any new objects added to this controller
    def on_object_added(event: ObjectAdded[T]) -> None:
        add_entities([event.obj])

    entry.async_on_unload(controller.subscribe(ObjectAdded, on_object_added))


def async_cleanup_entities(hass: HomeAssistant, entry: VantageConfigEntry) -> None:
    """Remove entities from HA that are no longer in the Vantage controller."""
    vantage = entry.runtime_data.client
    ent_reg = er.async_get(hass)
    for entity in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        # Entity IDs always start with the object ID, followed by an optional suffix
        vantage_id = int(entity.unique_id.split(":")[0])
        if vantage_id not in vantage:
            ent_reg.async_remove(entity.entity_id)


class VantageEntity[T: SystemObject](Entity):
    """Base class for Vantage entities."""

    _attr_should_poll = False
    _attr_has_entity_name = True
    _attr_translation_key = "vantage"

    _unavailable_logged: bool = False

    parent_obj: SystemObject | None = None

    def __init__(self, entry: VantageConfigEntry, controller: Controller[T], obj: T):
        """Initialize a generic Vantage entity."""
        self.entry = entry
        self.controller = controller
        self.obj = obj

    @property
    def client(self) -> Vantage:
        """Return the Vantage client."""
        return self.entry.runtime_data.client

    @property
    @override
    def unique_id(self) -> str:
        return str(self.obj.vid)

    @property
    @override
    def name(self) -> str | None:
        if self.parent_obj:
            return self.obj.name

        return None

    @property
    @override
    def device_info(self) -> DeviceInfo:
        if self.parent_obj:
            return vantage_device_info(self.hass, self.entry, self.parent_obj)

        return vantage_device_info(self.hass, self.entry, self.obj)

    @property
    @override
    def available(self) -> bool:
        return self.entry.runtime_data.connected and self._attr_available

    async def async_request_call[U](self, coro: Awaitable[U]) -> U:
        """Send a request to the Vantage controller."""
        try:
            return await coro
        except ClientError as err:
            if isinstance(err, LoginFailedError | LoginRequiredError):
                # If authentication fails, prompt the user to reconfigure.
                self.entry.async_start_reauth(self.hass)
            elif isinstance(err, InvalidObjectError):
                # If the object ID of a request is invalid, mark the entity as
                # unavailable. This can happen when the user deletes an object from the
                # Vantage project and we haven't refreshed the entity registry yet.
                self._attr_available = False
                self.async_write_ha_state()

            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="request_failed",
                translation_placeholders={
                    "entity_id": self.entity_id,
                    "error": str(err),
                },
            ) from err

    @override
    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass,
                self.entry.runtime_data.signal_connection_changed,
                self.async_write_ha_state,
            )
        )

        self.async_on_remove(
            self.controller.subscribe(ObjectUpdated, self._on_object_updated)
        )

        self.async_on_remove(
            self.controller.subscribe(ObjectDeleted, self._on_object_deleted)
        )

        # Log successful platform registration for keypad controls and triggers.
        if isinstance(self.parent_obj, Keypad):
            LOGGER.info(
                "Added keypad entity %s for button %s on keypad %s",
                self.entity_id,
                self.obj.vid,
                self.parent_obj.vid,
            )

    @override
    async def async_will_remove_from_hass(self) -> None:
        await super().async_will_remove_from_hass()

        # Log removal after Home Assistant has detached the entity from its platform.
        if isinstance(self.parent_obj, Keypad):
            LOGGER.info(
                "Removed keypad entity %s for button %s on keypad %s",
                self.entity_id,
                self.obj.vid,
                self.parent_obj.vid,
            )

    async def async_update(self) -> None:
        """Manually update the entity state, for polling entities."""
        try:
            await self.obj.fetch_state()
        except ClientError as err:
            self._attr_available = False
            if not self._unavailable_logged:
                self._unavailable_logged = True
                LOGGER.info("Entity %s unavailable: %s", self.entity_id, err)
        else:
            self._attr_available = True
            if self._unavailable_logged:
                self._unavailable_logged = False
                LOGGER.info("Entity %s back online", self.entity_id)

    def _on_object_updated(self, event: ObjectUpdated[T]) -> None:
        if event.obj != self.obj:
            return

        # If this object owns a device, update it in the device registry.
        dev_reg = dr.async_get(self.hass)
        if async_get_vantage_device(dev_reg, self.entry, str(self.obj.vid)):
            if self.registry_entry and self.registry_entry.config_entry_id:
                dev_reg.async_get_or_create(
                    config_entry_id=self.registry_entry.config_entry_id,
                    **vantage_device_info(self.hass, self.entry, self.obj),
                )

        # Tell HA the state has changed.
        self.async_write_ha_state()

    def _on_object_deleted(self, event: ObjectDeleted[T]) -> None:
        if event.obj != self.obj:
            return

        # Remove the entity from the entity registry.
        ent_reg = er.async_get(self.hass)
        if self.entity_id in ent_reg.entities:
            ent_reg.async_remove(self.entity_id)

        # If this object owns a device, remove it from the device registry.
        dev_reg = dr.async_get(self.hass)
        if device := async_get_vantage_device(dev_reg, self.entry, str(self.obj.vid)):
            dev_reg.async_remove_device(device.id)

        # Tell HA the state has changed.
        self.async_write_ha_state()


def keypad_station_for_button(
    entry: VantageConfigEntry, button: Button
) -> Keypad | None:
    """Return the keypad station that owns a button, if it is in this project."""
    station = entry.runtime_data.client.stations.get(button.parent.vid)
    return station if isinstance(station, Keypad) else None


def add_keypad_button_entities_from_controller(
    entry: VantageConfigEntry,
    async_add_entities: AddEntitiesCallback,
    entity_cls: type["VantageKeypadButtonEntity"],
) -> None:
    """Add entities only for buttons whose parent is a Vantage keypad station."""
    vantage = entry.runtime_data.client

    def add_buttons(buttons: Iterable[Button]) -> None:
        # A parent station may arrive after its buttons during parallel refresh.
        entities: list[VantageKeypadButtonEntity] = []
        for button in buttons:
            station = keypad_station_for_button(entry, button)
            if station is None:
                LOGGER.debug(
                    "Deferring keypad entity for button %s until station %s is loaded",
                    button.vid,
                    button.parent.vid,
                )
                continue

            try:
                entities.append(entity_cls(entry, vantage.buttons, button))
            except Exception:
                LOGGER.exception(
                    "Failed to create keypad entity for button %s on station %s",
                    button.vid,
                    station.vid,
                )
                raise

        if not entities:
            return

        try:
            async_add_entities(entities)
        except Exception:
            LOGGER.exception("Failed to add entities for Vantage keypad buttons")
            raise

        # Entity lifecycle logging records completed additions after HA assigns entity IDs.
        LOGGER.debug("Queued %d keypad button entities", len(entities))

    # Register the current inventory and subscribe for future button additions.
    add_buttons(vantage.buttons)

    def on_button_added(event: ObjectAdded[Button]) -> None:
        add_buttons([event.obj])

    entry.async_on_unload(vantage.buttons.subscribe(ObjectAdded, on_button_added))

    # Retry buttons skipped earlier if their keypad station is discovered later.
    def on_station_added(event: ObjectAdded[StationObject]) -> None:
        add_buttons(
            button for button in vantage.buttons if button.parent.vid == event.obj.vid
        )

    entry.async_on_unload(vantage.stations.subscribe(ObjectAdded, on_station_added))


class VantageKeypadButtonEntity(VantageEntity[Button]):
    """Base entity for keypad buttons, attached to their parent keypad device."""

    # Construction below guarantees that keypad entities always have a keypad parent.
    parent_obj: Keypad

    @property
    @override
    def name(self) -> str:
        """Use the button engraving as the Home Assistant display name."""
        text1, text2 = self.obj.text1, self.obj.text2
        if not text1.strip():
            return text2 if text2.strip() else self.obj.name
        if not text2.strip():
            return text1
        separator = "" if text1[-1].isspace() or text2[0].isspace() else " "
        return f"{text1}{separator}{text2}"

    @property
    @override
    def suggested_object_id(self) -> str:
        """Prefer the Vantage button name for the entity ID."""
        return self.obj.name or self.name

    def __init__(
        self,
        entry: VantageConfigEntry,
        controller: Controller[Button],
        obj: Button,
    ) -> None:
        """Initialize a button entity and require a resolved keypad parent."""
        super().__init__(entry, controller, obj)

        # Requiring a keypad parent prevents future button platforms creating stray devices.
        if not (station := keypad_station_for_button(entry, obj)):
            raise ValueError(f"Button {obj.vid} does not belong to a keypad station")
        self.parent_obj = station


class VantageGMemEntity(VantageEntity[GMem]):
    """Base class for Vantage Variable entities."""

    # Hide variables by default
    _attr_entity_registry_visible_default = False

    @property
    @override
    def name(self) -> str:
        return self.obj.name

    @property
    @override
    def device_info(self) -> DeviceInfo:
        # Attach variable entities to a "variables" virtual device
        device_info = DeviceInfo(
            identifiers={(DOMAIN, f"{self.obj.master}:variables")},
            name="Variables",
            manufacturer="Vantage",
            model="Variables",
            entry_type=dr.DeviceEntryType.SERVICE,
        )

        # Attach the master device
        device_info.update(via_device_info(self.hass, self.entry, str(self.obj.master)))
        return device_info
