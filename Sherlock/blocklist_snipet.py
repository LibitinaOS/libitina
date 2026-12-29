
#!/usr/bin/env python3
# Sherlock - search indexer
# Copyright (C) 2026 Pixel Prowler
# SPDX-License-Identifier: GPL-3.0-or-later
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.

# This file is a snipet of code used as an early blocklist
# this may or may not end up in the final product


                # Ignore files without an extension.
                if not path.suffix:
                    log.debug(f"{path_string} has no extension, ignoring")
                    continue
                else:
                    log.debug(f"{path_string} has extension, continuing")


                if path.suffix == ".dex" or path.suffix == ".class" or path.suffix == ".jsa" or path.suffix == ".so" or path.suffix == ".properties":
                    log.debug(f"file ext {path.suffix} is on the blocklist (java), ignoring")
                    continue

                if path.suffix == ".pyc" or path.suffix == ".pyo":
                    log.debug(f"file ext {path.suffix} is on the blocklist (python), ignoring")
                    continue

                if path.suffix == ".rpyc" or path.suffix == ".rpa":
                    log.debug(f"file ext {path.suffix} is on the blocklist (renpy), ignoring")
                    continue

                if path.suffix == ".mca" or path.suffix == ".dat" or path.suffix == ".dat_old":
                    log.debug(f"file ext {path.suffix} is on the blocklist (minecraft je related files), ignoring")
                    continue

                if path.suffix == ".idsig":
                    log.debug(f"file ext {path.suffix} is on the blocklist (android apk sig?), ignoring")
                    continue

                if path.suffix == ".bin":
                    log.debug(f"file ext {path.suffix} is on the blocklist (binaries), ignoring")
                    continue


                if path.suffix == ".so" or path.suffix == ".o":
                    log.debug(f"file ext {path.suffix} is on the blocklist (linux libraries), ignoring")
                    continue

                if path.suffix == ".dll" or path.suffix == ".sys":
                    log.debug(f"file ext {path.suffix} is on the blocklist (windows libraries), ignoring")
                    continue

                if path.suffix == ".efi":
                    log.debug(f"file ext {path.suffix} is on the blocklist (efi files), ignoring")
                    continue

                if path.suffix == ".lock":
                    log.debug(f"file ext {path.suffix} is on the blocklist (lockfiles), ignoring")
                    continue

                if path.suffix == ".certs" or path.suffix == ".properties":
                    log.debug(f"file ext {path.suffix} is on the blocklist (misc?), ignoring")
                    continue