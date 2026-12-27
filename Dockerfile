FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive
ENV DISPLAY=:99

RUN apt-get update && apt-get install -y --no-install-recommends \
    xvfb \
    openbox \
    x11vnc \
    wget \
    ca-certificates \
    fonts-liberation \
    fonts-noto-color-emoji \
    && wget -q https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb \
    && apt-get install -y ./google-chrome-stable_current_amd64.deb \
    && rm -f google-chrome-stable_current_amd64.deb \
    && rm -rf /var/lib/apt/lists/*

# Jangan menamai dengan ./config/google-chrome karena membuat port 9222 tidak
# aktif dengan alasan keamanan
RUN mkdir -p /home/ubuntu/.config/chrome \
    && chown -R ubuntu:ubuntu /home/ubuntu/.config

COPY entrypoint.sh /entrypoint.sh

USER ubuntu
WORKDIR /home/ubuntu

CMD ["sh", "/entrypoint.sh"]
