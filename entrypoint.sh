set -e

# Hapus sisa lock X11 jika container sebelumnya crash
rm -f /tmp/.X99-lock /tmp/.X11-unix/X99

Xvfb :99 -screen 0 1280x720x24 -ac +extension GLX +render -noreset &
sleep 1

openbox &

if [ -n "$VNC_PASS" ]; then
    x11vnc -display :99 -forever -shared -rfbport 5900 -passwd "$VNC_PASS" &
else
    x11vnc -display :99 -forever -shared -rfbport 5900 -nopw &
fi

exec google-chrome \
    --user-data-dir=/home/ubuntu/.config/chrome \
    --no-first-run \
    --no-default-browser-check \
    --disable-dev-shm-usage \
    --no-sandbox \
    --disable-crash-reporter \
    --disable-gpu \
    --start-maximized \
    --remote-debugging-address=0.0.0.0 \
    --remote-debugging-port=9222
