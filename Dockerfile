# Build stage - includes compilation tools
FROM debian:trixie-slim AS builder

# Versie van de lg C-library (https://github.com/joan2937/lg/tags).
# Moet bij de lgpio-versie in trixie_requirements.txt passen (lgpio==0.2.2.0).
ARG LG_VERSION=v0.2.2

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        python3 \
        python3-dev \
        python3-pip \
        python3-setuptools \
        python3-wheel \
        gcc \
        g++ \
        make \
        swig \
        curl \
        ca-certificates \
        libffi-dev \
        libssl-dev && \
    rm -rf /var/lib/apt/lists/*

# Compileer en installeer de onderliggende 'lg' C-library (gepind op een release-tag).
# curl -f zorgt dat de build faalt bij een 404 i.p.v. een kapot archief te verwerken.
RUN curl -fsSL "https://github.com/joan2937/lg/archive/refs/tags/${LG_VERSION}.tar.gz" \
        | tar xz -C /tmp && \
    cd /tmp/lg-* && make && make install && \
    rm -rf /tmp/lg-*

# Installeer Python-packages (lgpio compileert tegen liblgpio).
# Het pad is afgeleid van de Python-versie in de image; de check erna zorgt dat
# de COPY-regels in de runtime-stage (python3.13) nooit stil mis kunnen gaan.
COPY requirements.txt /tmp/requirements.txt
RUN PYV=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")') && \
    test "$PYV" = "3.13" || { echo "Python is $PYV, niet 3.13: pas de COPY-paden in de runtime-stage aan"; exit 1; } && \
    pip3 install --target=/install/lib/python${PYV}/site-packages \
        --no-cache-dir --break-system-packages -r /tmp/requirements.txt

# Runtime stage - minimal dependencies
FROM debian:trixie-slim

ENV TZ="Europe/Amsterdam" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    GPIOZERO_PIN_FACTORY=lgpio \
    LG_WD=/tmp

# Installeer alleen runtime-dependencies (geen build tools)
RUN apt-get update && \
    apt-get upgrade -y && \
    apt-get install -y --no-install-recommends \
        python3 \
        python3-cffi \
        python3-cryptography \
        python3-bcrypt \
        python3-falcon \
        python3-cairo \
        python3-apt \
        python3-nacl \
        ca-certificates \
        net-tools \
        nginx-full \
        php-fpm \
        php-sqlite3 \
        sqlite3 \
        vim \
        cron \
        sudo \
        logrotate \
        curl \
        iputils-ping \
        iproute2 \
        libffi8 \
        libssl3t64 \
        socat && \
    apt-get clean && \
    rm -rf /var/lib/apt/lists/*

# Kopieer de gecompileerde liblgpio-libraries uit de builder en ververs de linker-cache
COPY --from=builder /usr/local/lib/liblgpio* /usr/local/lib/
RUN ldconfig

# Kopieer de gecompileerde Python-packages (trixie = Python 3.13)
COPY --from=builder /install/lib/python3.13/site-packages /usr/local/lib/python3.13/dist-packages
COPY --from=builder /install/lib/python3.13/site-packages/bin /usr/local/bin

# Groepen en gebruiker
RUN groupadd -g 1002 gpio && \
    groupadd -g 1001 p1mon && \
    useradd -m -u 1001 -g 1001 -s /bin/bash p1mon && \
    usermod -aG p1mon www-data && \
    usermod -aG www-data,gpio,dialout p1mon

# Sudo
RUN echo "p1mon ALL=(ALL) NOPASSWD: ALL" >> /etc/sudoers && \
    echo "www-data ALL=(p1mon) NOPASSWD: /p1mon/scripts/*" >> /etc/sudoers

# Controleer dat de kritieke packages importeerbaar zijn (draait per platform in de multiarch-build)
RUN python3 -c "import psutil, pytz, crontab, gpiozero, lgpio, cffi, cryptography; print('OK: alle kritieke imports geslaagd')"

# Applicatiebestanden
COPY --chown=p1mon:p1mon p1mon/ /p1mon/
COPY addonsbin /
COPY --chown=p1mon:p1mon addons /

# Tijdelijk ZONDER foutonderdrukking, zodat Python 3.13-incompatibiliteiten in de app
# zichtbaar worden. Zet er na controle eventueel '|| true' weer achter.
RUN python3 -m compileall -q /p1mon/

HEALTHCHECK --interval=30s --timeout=3s --start-period=40s --retries=3 \
    CMD curl -f http://127.0.0.1/nginx_status/ || exit 1

USER p1mon

ENTRYPOINT ["/entrypoint.sh"]
