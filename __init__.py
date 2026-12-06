import time
import threading
import comfy.model_management as mm
from server import PromptServer

class AnyType(str):
    def __ne__(self, __value: object) -> bool:
        return False

any_type = AnyType("*")

MODE_FULL_PURGE = "Full Purge (VRAM + RAM)"
MODE_OFFLOAD_RAM = "Offload to RAM (Keep in RAM)"
MODE_CACHE_ONLY = "OFF (Cache Only / Keep in VRAM)"

class PurgeVRAMNode:
    _timer = None
    _generation = 0
    _lock = threading.Lock()

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "anything": (any_type, {}),
            },
            "optional": {
                "delay_seconds": ("FLOAT", {
                    "default": 3.0,
                    "min": 0.0,
                    "max": 3600.0,
                    "step": 1.0
                }),
                "purge_mode": ([
                    MODE_FULL_PURGE,
                    MODE_OFFLOAD_RAM,
                    MODE_CACHE_ONLY
                ], {"default": MODE_FULL_PURGE}),
                "notify_ui": ("BOOLEAN", {"default": True}),
            }
        }

    RETURN_TYPES = (any_type,)
    RETURN_NAMES = ("output",)
    FUNCTION = "purge"
    CATEGORY = "utils"
    OUTPUT_NODE = True

    @classmethod
    def IS_CHANGED(cls, **kwargs):
        return time.time()

    @classmethod
    def _send_notification(cls, message, notify_ui):
        if not notify_ui:
            return
        try:
            PromptServer.instance.send_sync("purge_vram_status", {"message": message})
        except Exception:
            pass

    @classmethod
    def _request_purge(cls, queue, purge_mode):
        queue.set_flag("unload_models", True)
        if purge_mode == MODE_FULL_PURGE:
            queue.set_flag("free_memory", True)

    @classmethod
    def _execute_purge(cls, generation, delay_seconds, purge_mode, notify_ui):
        with cls._lock:
            if generation != cls._generation:
                return
            try:
                queue = PromptServer.instance.prompt_queue
                with queue.mutex:
                    busy = bool(queue.currently_running or queue.queue)
                    if not busy and purge_mode != MODE_CACHE_ONLY:
                        cls._request_purge(queue, purge_mode)

                if busy:
                    print(f"[PurgeVRAM] ComfyUI is busy. Postponing purge for {delay_seconds}s...")
                    cls._schedule_timer_unlocked(delay_seconds, purge_mode, notify_ui)
                    return

                cls._timer = None
                if purge_mode == MODE_CACHE_ONLY:
                    mm.soft_empty_cache()
                    message = "Unused VRAM cache cleaned (Models kept in VRAM)."
                else:
                    message = f"Purge requested: {purge_mode}"
                print(f"[PurgeVRAM] {message}")
                cls._send_notification(message, notify_ui)
            except Exception as e:
                print(f"[PurgeVRAM] Error during purge: {e}")

    @classmethod
    def _cancel_timer_unlocked(cls):
        cls._generation += 1
        if cls._timer is not None:
            cls._timer.cancel()
            cls._timer = None

    @classmethod
    def _schedule_timer_unlocked(cls, delay_seconds, purge_mode, notify_ui):
        cls._cancel_timer_unlocked()
        cls._timer = threading.Timer(
            delay_seconds,
            cls._execute_purge,
            args=[cls._generation, delay_seconds, purge_mode, notify_ui],
        )
        cls._timer.daemon = True
        cls._timer.start()

    def purge(self, anything, delay_seconds=3.0, purge_mode=MODE_FULL_PURGE, notify_ui=True):
        cls = type(self)
        with cls._lock:
            if delay_seconds > 0:
                cls._schedule_timer_unlocked(delay_seconds, purge_mode, notify_ui)
                print(f"[PurgeVRAM] Scheduled ({purge_mode}) in {delay_seconds} seconds.")
            else:
                cls._cancel_timer_unlocked()
                if purge_mode != MODE_CACHE_ONLY:
                    mm.unload_all_models()
                if purge_mode == MODE_FULL_PURGE:
                    cls._request_purge(PromptServer.instance.prompt_queue, purge_mode)
                mm.soft_empty_cache()
                message = f"Immediate purge: {purge_mode}"
                print(f"[PurgeVRAM] {message}")
                cls._send_notification(message, notify_ui)

        return (anything,)

NODE_CLASS_MAPPINGS = {
    "PurgeVRAMNode": PurgeVRAMNode
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "PurgeVRAMNode": "Purge VRAM (Delayed)"
}

WEB_DIRECTORY = "./web"

__all__ = ["NODE_CLASS_MAPPINGS", "NODE_DISPLAY_NAME_MAPPINGS", "WEB_DIRECTORY"]
