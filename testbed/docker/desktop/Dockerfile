FROM ubuntu:24.04
ENV DEBIAN_FRONTEND=noninteractive DISPLAY=:1 LANG=en_US.UTF-8 LC_ALL=en_US.UTF-8
RUN apt-get update && apt-get install -y --no-install-recommends \
    python3 python3-venv python3-tk python3-dev build-essential curl ca-certificates unzip zip \
    xfce4 xfce4-terminal xvfb xauth x11-utils x11-xserver-utils dbus-x11 wmctrl xdotool \
    fonts-liberation fonts-dejavu fonts-noto-color-emoji locales sudo git socat tmux \
    openssh-server openvpn supervisor procps scrot libnss3 libatk-bridge2.0-0 libdrm2 \
    libxkbcommon0 libgbm1 libasound2t64 libgtk-3-0 libxtst6 libxi6 ffmpeg && \
    locale-gen en_US.UTF-8 && rm -rf /var/lib/apt/lists/*
RUN userdel -r ubuntu && useradd -m -s /bin/bash user && echo 'user:password' | chpasswd && \
    echo 'user ALL=(ALL) NOPASSWD: ALL' > /etc/sudoers.d/user && \
    mkdir -p /home/user/.ssh /run/sshd /opt/rtc /var/log/rtc && chown -R user:user /home/user
RUN curl -fsSL https://storage.googleapis.com/chrome-for-testing-public/157.0.8103.78/linux64/chrome-linux64.zip -o /tmp/chrome.zip && \
    echo '9f79a5ef7c55c3464c747d2bbafb1956  /tmp/chrome.zip' | md5sum -c - && \
    unzip -q /tmp/chrome.zip -d /opt && rm /tmp/chrome.zip
RUN --mount=type=cache,target=/root/.cache/pip \
    python3 -m venv /opt/venv && /opt/venv/bin/pip install --timeout 120 \
    PyAutoGUI==0.9.54 pillow==13.0.0 playwright==1.58.0 && \
    /opt/venv/bin/pip check && \
    python3 -m venv /home/user/.venv && /home/user/.venv/bin/pip install --timeout 120 PyAutoGUI==0.9.54 && chown -R user:user /home/user/.venv && \
    echo 'export PATH=/home/user/.venv/bin:$PATH' >> /home/user/.bashrc
ENV PATH=/home/user/.venv/bin:/opt/venv/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
ENV PIP_DISABLE_PIP_VERSION_CHECK=1
RUN curl -fsSL https://github.com/trycua/cua/releases/download/cua-driver-rs-v0.53.0/cua-driver-rs-0.53.0-linux-x86_64-binary.tar.gz -o /tmp/driver.tar.gz && \
    echo 'fdee86c42b3f1f43916887f05e38cc6b79883668cde55c29ca862abb09db1908  /tmp/driver.tar.gz' | sha256sum -c - && \
    mkdir /opt/cua-driver && tar xzf /tmp/driver.tar.gz -C /opt/cua-driver && rm /tmp/driver.tar.gz && \
    ln -s /opt/cua-driver/cua-driver /usr/local/bin/cua-driver && cua-driver --version
ENV XDG_SESSION_TYPE=x11 DO_NOT_TRACK=1
ENV CUA_DRIVER_RS_MCP_HTTP_PORT=8002
COPY docker/desktop/google-chrome /usr/local/bin/google-chrome
COPY docker/desktop/systemctl /usr/local/bin/systemctl
COPY docker/desktop/gnome-terminal /usr/local/bin/gnome-terminal
COPY docker/desktop/entrypoint.sh /opt/rtc/entrypoint.sh
COPY docker/desktop/supervisord.conf /etc/supervisor/rtc.conf
COPY docker/desktop/bridge.py /opt/rtc/bridge.py
COPY docker/desktop/driver_control.py /opt/rtc/driver_control.py
RUN touch /home/user/.Xauthority && chown user:user /home/user/.Xauthority && \
    chmod +x /usr/local/bin/google-chrome /usr/local/bin/systemctl /usr/local/bin/gnome-terminal /opt/rtc/entrypoint.sh && \
    ln -s /usr/bin/xfce4-terminal /usr/local/bin/gnome-terminal.real && \
    openvpn --genkey secret /etc/openvpn/rtc.key && \
    printf 'dev null\nproto udp\nport 1194\nsecret /etc/openvpn/rtc.key\ncipher AES-256-CBC\n' > /etc/openvpn/rtc.conf
EXPOSE 8000
CMD ["/opt/rtc/entrypoint.sh"]
