"""Set up Continuous Conversation."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant

from .history import History
from .pipeline_compat import install_pipeline_compat

PLATFORMS = [Platform.CONVERSATION, Platform.SELECT]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Load entities and reload them when persistent options change."""
    remove_patch = install_pipeline_compat(hass, entry.entry_id)
    history = None
    try:
        if entry.options.get("voice_history", False):
            history = History(hass, entry.entry_id)
            await history.start()
        await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    except BaseException:
        remove_patch()
        if history:
            history.unregister()
        raise
    entry.runtime_data = (remove_patch, history)
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))
    return True


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Apply updated options."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload both platforms."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        remove_patch, history = entry.runtime_data
        remove_patch()
        if history:
            await history.stop()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete saved transcripts when removing the integration."""
    await History(hass, entry.entry_id).store.async_remove()
