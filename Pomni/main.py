#!/usr/bin/env python3

import ctypes as C
import os
import time
import signal
import faulthandler

faulthandler.enable()

P = C.c_void_p
I = C.c_int
U = C.c_uint32
B = C.c_bool
S = C.c_char_p
F = C.c_float

wl = C.CDLL("libwayland-server.so.0", mode=C.RTLD_GLOBAL)

wlr = C.CDLL(
    os.environ.get("WLROOTS_LIB", "libwlroots-0.20.so"),
    mode=C.RTLD_GLOBAL
)


def bind(lib, name, result, *args):
    func = getattr(lib, name)
    func.restype = result
    func.argtypes = list(args)
    return func


def wayland(name, result, *args):
    return bind(wl, name, result, *args)


def wlroots(name, result, *args):
    return bind(wlr, name, result, *args)


def check(value, name):
    if not value:
        raise RuntimeError(f"{name} failed")
    return value


class Timespec(C.Structure):
    _fields_ = [
        ("tv_sec", C.c_long),
        ("tv_nsec", C.c_long),
    ]


# libwayland-server bindings

display_create = wayland(
    "wl_display_create", P
)

display_destroy = wayland(
    "wl_display_destroy", None, P
)

display_destroy_clients = wayland(
    "wl_display_destroy_clients", None, P
)

display_get_event_loop = wayland(
    "wl_display_get_event_loop", P, P
)

display_add_socket_auto = wayland(
    "wl_display_add_socket_auto", S, P
)

display_flush_clients = wayland(
    "wl_display_flush_clients", None, P
)

event_loop_dispatch = wayland(
    "wl_event_loop_dispatch", I, P, I
)


# Backend bindings

backend_create = wlroots(
    "wlr_wl_backend_create", P, P, P
)

backend_start = wlroots(
    "wlr_backend_start", B, P
)

backend_destroy = wlroots(
    "wlr_backend_destroy", None, P
)

output_create = wlroots(
    "wlr_wl_output_create", P, P
)

output_set_title = wlroots(
    "wlr_wl_output_set_title", None, P, S
)


# Rendering bindings

renderer_create = wlroots(
    "wlr_renderer_autocreate", P, P
)

renderer_init = wlroots(
    "wlr_renderer_init_wl_display", B, P, P
)

renderer_destroy = wlroots(
    "wlr_renderer_destroy", None, P
)

allocator_create = wlroots(
    "wlr_allocator_autocreate", P, P, P
)

allocator_destroy = wlroots(
    "wlr_allocator_destroy", None, P
)

output_init_render = wlroots(
    "wlr_output_init_render", B, P, P, P
)


# Wayland protocol bindings

compositor_create = wlroots(
    "wlr_compositor_create", P, P, U, P
)

subcompositor_create = wlroots(
    "wlr_subcompositor_create", P, P
)

data_device_manager_create = wlroots(
    "wlr_data_device_manager_create", P, P
)

output_layout_create = wlroots(
    "wlr_output_layout_create", P, P
)

output_layout_add_auto = wlroots(
    "wlr_output_layout_add_auto", P, P, P
)

output_layout_destroy = wlroots(
    "wlr_output_layout_destroy", None, P
)


# Scene graph bindings

scene_create = wlroots(
    "wlr_scene_create", P
)

scene_rect_create = wlroots(
    "wlr_scene_rect_create",
    P, P, I, I, C.POINTER(F)
)

scene_node_set_position = wlroots(
    "wlr_scene_node_set_position",
    None, P, I, I
)

scene_node_destroy = wlroots(
    "wlr_scene_node_destroy", None, P
)

scene_output_create = wlroots(
    "wlr_scene_output_create", P, P, P
)

scene_output_commit = wlroots(
    "wlr_scene_output_commit", B, P, P
)

scene_output_send_frame_done = wlroots(
    "wlr_scene_output_send_frame_done",
    None, P, C.POINTER(Timespec)
)

scene_output_needs_frame = wlroots(
    "wlr_scene_output_needs_frame", B, P
)

scene_attach_output_layout = wlroots(
    "wlr_scene_attach_output_layout", P, P, P
)

scene_output_layout_add_output = wlroots(
    "wlr_scene_output_layout_add_output",
    None, P, P, P
)


class Compositor:
    def __init__(self):
        self.running = True

        self.display = check(
            display_create(), "display_create"
        )

        self.loop = check(
            display_get_event_loop(self.display),
            "display_get_event_loop"
        )

        self.backend = check(
            backend_create(self.loop, None),
            "backend_create"
        )

        self.renderer = check(
            renderer_create(self.backend),
            "renderer_create"
        )

        check(
            renderer_init(self.renderer, self.display),
            "renderer_init"
        )

        self.allocator = check(
            allocator_create(self.backend, self.renderer),
            "allocator_create"
        )

        self.compositor = check(
            compositor_create(
                self.display, 5, self.renderer
            ),
            "compositor_create"
        )

        subcompositor_create(self.display)
        data_device_manager_create(self.display)

        self.layout = check(
            output_layout_create(self.display),
            "output_layout_create"
        )

        self.scene = check(
            scene_create(), "scene_create"
        )

        self.scene_layout = check(
            scene_attach_output_layout(
                self.scene, self.layout
            ),
            "scene_attach_output_layout"
        )

        self.socket = check(
            display_add_socket_auto(self.display),
            "display_add_socket_auto"
        ).decode()

        check(
            backend_start(self.backend),
            "backend_start"
        )

        self.output = check(
            output_create(self.backend),
            "output_create"
        )

        output_set_title(
            self.output, b"Python wlroots compositor"
        )

        check(
            output_init_render(
                self.output,
                self.allocator,
                self.renderer
            ),
            "output_init_render"
        )

        layout_output = check(
            output_layout_add_auto(
                self.layout, self.output
            ),
            "output_layout_add_auto"
        )

        self.scene_output = check(
            scene_output_create(
                self.scene, self.output
            ),
            "scene_output_create"
        )

        scene_output_layout_add_output(
            self.scene_layout,
            layout_output,
            self.scene_output
        )

        self.create_scene()

    def create_scene(self):
        # wlr_scene starts with a wlr_scene_tree.
        # wlr_scene_tree starts with a wlr_scene_node.
        # Their addresses therefore coincide.

        root = self.scene

        background = (F * 4)(
            0.04, 0.04, 0.06, 1.0
        )

        pink = (F * 4)(
            1.0, 0.0, 170 / 255, 1.0
        )

        self.background = check(
            scene_rect_create(
                root, 4096, 4096, background
            ),
            "background"
        )

        self.rectangle = check(
            scene_rect_create(
                root, 320, 180, pink
            ),
            "rectangle"
        )

        scene_node_set_position(
            self.rectangle, 100, 100
        )

    def stop(self, *_):
        self.running = False

    def run(self):
        signal.signal(signal.SIGINT, self.stop)
        signal.signal(signal.SIGTERM, self.stop)

        print("Compositor started")
        print(f"WAYLAND_DISPLAY={self.socket}")
        print("Press Ctrl+C to stop")

        try:
            while self.running:
                if event_loop_dispatch(self.loop, 16) < 0:
                    break

                if scene_output_needs_frame(
                    self.scene_output
                ):
                    if scene_output_commit(
                        self.scene_output, None
                    ):
                        ns = time.monotonic_ns()

                        now = Timespec(
                            ns // 1_000_000_000,
                            ns % 1_000_000_000
                        )

                        scene_output_send_frame_done(
                            self.scene_output,
                            C.byref(now)
                        )

                display_flush_clients(self.display)

        finally:
            self.destroy()

    def destroy(self):
        display_destroy_clients(self.display)
        scene_node_destroy(self.scene)
        output_layout_destroy(self.layout)
        backend_destroy(self.backend)
        allocator_destroy(self.allocator)
        renderer_destroy(self.renderer)
        display_destroy(self.display)

        print("Compositor stopped")


if __name__ == "__main__":
    Compositor().run()