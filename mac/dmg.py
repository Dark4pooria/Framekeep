"""How the disk image's window looks. Read by dmgbuild, which adds `defines`."""
files = [defines["app"]]  # noqa: F821
symlinks = {"Applications": "/Applications"}
background = defines["background"]  # noqa: F821
icon = defines["icon"]  # noqa: F821
format = "ULMO"
window_rect = ((240, 160), (660, 440))
default_view = "icon-view"
icon_size = 120
text_size = 13
icon_locations = {"Framekeep.app": (180, 205), "Applications": (480, 205)}
