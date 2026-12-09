#!/bin/bash
# JobFinder for macOS: DOUBLE-CLICK this file. It opens Terminal and does everything: checks the Mac, starts Docker Desktop if needed,
# creates your secrets the first time, builds and starts JobFinder, offers to create your administrator account, opens the app.
# First time only: macOS blocks files downloaded from the Internet. Right-click this file > Open > Open.
# It only runs ./jf (same folder), which touches nothing outside this folder and Docker.
cd "$(dirname "$0")" || exit 1
./jf guided
rc=$?
echo ""
echo "Press Return to close this window."
read -r _
exit $rc
