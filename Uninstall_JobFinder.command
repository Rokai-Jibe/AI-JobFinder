#!/bin/bash
# Uninstall helper for macOS: DOUBLE-CLICK this file (first time: right-click > Open > Open).
# A menu lets you remove JobFinder (keeping or deleting its data) and/or Docker Desktop. Nothing is removed without you typing
# a confirmation word. It only runs ./jf uninstall (same folder).
cd "$(dirname "$0")" || exit 1
./jf uninstall
rc=$?
echo ""
echo "Press Return to close this window."
read -r _
exit $rc
