# Project Libitina
LibitinaOS is a project to share a common Linux operating system and shell among many class of devices, such as phones, laptops, desktops, handhelds, and other devices.

> [!WARNING]
> You really ahouldn't be using this on your main device right now, as it is very early in development and is missing many features most people would need from a system.

# Bases
There are 4 base operating system options that we currently test with, Debian, Nura, Arch Linux ARM, and Alpine, although the components can run on many Linux distros.

## Debian
Debian GNU/Linux is the main Linux distro used by LibitinaOS, and is the distro that official LibitinaOS images built with BuildTool use. 

## Nura
Nura, formerly postmarketOS, is a Linux distro that is made for mobile devices.
 
## Arch Linux ARM
Arch Linux ARM is a version of the popular Arch Linux distro for ARM based system. Currently, this is supported due to it being one of the only distro options supported by Aurora Linux.

## Alpine
Alpine is the base of Nura, and is itself a very minimal Linux distro. Currently only supported for the 2nd generation Amazon Echo Dot (biscut).

# Tested devices
* LG Google Nexus 5 (hammerhead)
    * Tested with Nura
* Apple MacBook Neo
    * Tested with Arch Linux

# YuiHirasawa, the shell
YuiHirasawa is the main shell of the system, responsible for the desktop wallpaper, application launcher, control center, etc.

Nana, Yui's TV mode, provides a remote-friendly app grid and a screensaver that
starts after two minutes of idle time. See the [Yui shell documentation](YuiHirasawa/README.md)
for TV controls, banner settings, and playback inhibition. Raspberry Pi users
can also set up an [HDMI-CEC remote](Control/CEC/README.md).

## Forum

[Forum](Applications/Production/Yui/Forum/Readme.md) is LibitinaOS's experimental web
browser. Launch it from Nana to open the fullscreen TV interface with directional
navigation and an on-screen keyboard.

## Project documentation

The [LibitinaOS system overview](Documentation/LibitinaOS%20Documentation.docx)
covers the shell, applications, and build and installation tools.

# Velocity
Velocity is the system feature flag store, used to allow experimental options to be turned off/on without modifying the system.

See the [Velocity documentation](Velocity/README.md) for setup and commands.
