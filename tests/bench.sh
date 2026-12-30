#!/bin/sh
# Prepares an Ubuntu 24.04 that exists only for tests, so that hardly any test is skipped.
#
#   sh tests/bench.sh FOLDER
#
# puts what is not in Ubuntu into FOLDER, and the settings that the tests look for into FOLDER/env.  It installs
# packages and replaces the settings of Samba.  Do not run it on a computer you use.
set -eu
here=$(cd "$(dirname "$0")" && pwd)
mkdir -p "$1"
bench=$(cd "$1" && pwd)

sudo apt-get update
sudo apt-get install -y --install-recommends avahi-daemon cups cups-backend-bjnp cups-bsd cups-client cups-filters cups-ipp-utils \
  cups-ppdc ghostscript hp2xx jbigkit-bin libcups2-dev libcupsimage2-dev liblouis-bin obexpushd printer-driver-all \
  printer-driver-escpr printer-driver-foo2zjs printer-driver-gutenprint printer-driver-hpcups printer-driver-ptouch \
  samba smbclient snmpd unzip
cc -o "$bench/rasdump" "$here/rasdump.c" -lcupsimage -lcups

fetch() {
  [ -s "$bench/$(basename "$1")" ] || curl -fsSL --retry 3 -o "$bench/$(basename "$1")" "$1"
}

checkout() {
  [ -d "$bench/$1/.git" ] && return
  git init -q "$bench/$1"
  git -C "$bench/$1" fetch -q --depth 1 "https://github.com/$2" "$3"
  git -C "$bench/$1" checkout -q FETCH_HEAD
}

# GhostPCL: the last release that has a program for Linux
fetch https://github.com/ArtifexSoftware/ghostpdl-downloads/releases/download/gs1000/ghostpcl-10.0.0-linux-x86_64.tgz
echo "46167f9fa0e61c8f666cae58e1ff815c1f8a32da59ac7e562e27f6545a3e6d093f233f84731b029bfcbac942067dc1ae822436c4beebf4fc274d4de649e2e2b1  $bench/ghostpcl-10.0.0-linux-x86_64.tgz" | sha512sum -c -
tar -xzf "$bench/ghostpcl-10.0.0-linux-x86_64.tgz" -C "$bench"

# The self-certification tests of the Printer Working Group, with its sample pages.  They ask for some of the samples by an
# older name.  And ipptool stops at the first file that is not there, even where it would skip the test: the samples for
# resolutions that no printer here has are empty files, with which a test fails if it is not skipped.
mkdir -p "$bench/pwg"
cp /usr/share/cups/ipptool/* "$bench/pwg/"
for dpi in 150 300 600; do
  fetch "https://ftp.pwg.org/pub/pwg/ipp/examples/pwg-raster-samples-${dpi}dpi-20180607.zip"
  unzip -qo "$bench/pwg-raster-samples-${dpi}dpi-20180607.zip" -d "$bench/pwg"
done
cp "$bench"/pwg/pwg-raster-samples-300dpi/originals/* "$bench/pwg/"
grep -oh 'pwg-raster-samples-[^ "]*\.pwg' "$bench/pwg/ipp-everywhere.test" | sort -u | while read -r name; do
  mkdir -p "$bench/pwg/$(dirname "$name")"
  [ -e "$bench/pwg/$name" ] || cp "$bench/pwg/$(echo "$name" | sed s/.jpg-4x6/-4x6/)" "$bench/pwg/$name" 2> /dev/null || : > "$bench/pwg/$name"
done

# The decoders of foo2zjs with the JBIG code that they were written for.  Ubuntu's own use another version of it: some of
# them crash, and one loses a color, on foo2zjs's own pages as well.
checkout foo2zjs mikerr/foo2zjs 2bcd0fc914974c328dbf30d5714c3fd579c6d74d
for name in zjs xqx qpdl hbpl lava opl hiperc oak slx; do
  (cd "$bench/foo2zjs" && sudo cc -O2 -w -o "/usr/local/bin/${name}decode" "${name}decode.c" jbig.c jbig_ar.c)
done

checkout foomatic-db OpenPrinting/foomatic-db a097433135d5b2dfc01d1bc0088b9ad108f7ba93
checkout escpos-php mike42/escpos-php 5a835588f04a1b919c58a1cb23f4bc7fb6435e74

# A shared printer that keeps the last job
share=/var/spool/printglot-bench
sudo mkdir -p "$share"
sudo chmod 1777 "$share"
sudo tee /etc/samba/smb.conf > /dev/null << END
[global]
  map to guest = Bad User
  load printers = no
  printing = bsd
  printcap name = /dev/null
[bench]
  path = $share
  printable = yes
  guest ok = yes
  print command = cp %s $share/last.job; rm -f %s
END
sudo systemctl restart smbd cups avahi-daemon

cat > "$bench/env" << END
GPCL6=$(ls "$bench"/ghostpcl-10.0.0-linux-x86_64/gpcl6*)
RASDUMP=$bench/rasdump
PWG_SUITE=$bench/pwg
FOOMATIC_DB=$bench/foomatic-db
ESCPOS_PHP=$bench/escpos-php
SMB_PRINTER=smb://127.0.0.1/bench
SMB_OUTPUT=$share/last.job
END
cat "$bench/env"
