#!/usr/bin/env python3
# Zet de optionele webauthenticatie aan of uit, wordt als root door entrypoint.sh gestart.
# Aan als WEB_AUTH_PASSWORD gevuld is. Bij een fout stopt het script met een foutcode
# zodat de webserver niet onbeveiligd start.
import json
import os
import re
import secrets
import shutil
import sys

import bcrypt

RUN_DIR    = '/run/p1mon-auth'
HTTP_CONF  = '/etc/nginx/conf.d/p1mon-auth.conf'
SERVER_DIR = '/etc/nginx/p1mon-auth'
LOG_DIR    = '/var/log/p1monitor'
LOG_FILE   = LOG_DIR + '/P1Weblogin.log'
PHP_SOCKET = '/run/php/php8.4-fpm.sock'
MIN_LENGTH = 12 # korter mag, maar geeft een waarschuwing.
MAX_LENGTH = 72 # bcrypt gebruikt niet meer bytes.

# Staat op http niveau, zodat ook server blokken die P1Monitor later zelf maakt
# afgeschermd zijn (zonder de locations hieronder geven die een fout, geen toegang).
HTTP_TEMPLATE = '''# gemaakt door setup_auth.py, niet aanpassen.
map $http_authorization $p1mon_basic_key { "" ""; default $binary_remote_addr; }
map $request_method $p1mon_login_key { default ""; POST $binary_remote_addr; }
limit_req_zone $p1mon_basic_key zone=p1mon_basic:1m rate=5r/s;
limit_req_zone $p1mon_login_key zone=p1mon_login:1m rate=10r/m;
limit_req_status 429;
limit_req zone=p1mon_basic burst=20 nodelay;
auth_request /_p1mon_auth_check;
'''

SERVER_TEMPLATE = '''# gemaakt door setup_auth.py, niet aanpassen.
absolute_redirect off;
error_page 401 = @p1mon_login;

location = /_p1mon_auth_check {
    internal;
    auth_request off;
    include fastcgi_params;
    fastcgi_param SCRIPT_FILENAME /p1mon/auth/check.php;
    fastcgi_param CONTENT_LENGTH "";
    fastcgi_pass_request_body off;
    fastcgi_pass unix:@SOCKET@;
}

location ~ ^/auth/(login|logout)$ {
    auth_request off;
    limit_req zone=p1mon_login burst=5 nodelay;
    include fastcgi_params;
    fastcgi_param SCRIPT_FILENAME /p1mon/auth/login.php;
    fastcgi_pass unix:@SOCKET@;
}

# een browser gaat naar de loginpagina, scripts en API clients krijgen een 401.
location @p1mon_login {
    auth_request off;
    if ($http_accept ~* "text/html") {
        return 302 @PREFIX@/auth/login?next=$request_uri;
    }
    add_header WWW-Authenticate 'Basic realm="P1 Monitor"' always;
    return 401;
}
'''


def disable():
    if os.path.exists(HTTP_CONF):
        os.remove(HTTP_CONF)
    shutil.rmtree(SERVER_DIR, ignore_errors=True)
    shutil.rmtree(RUN_DIR, ignore_errors=True)


def write(path, text, mode, group=None):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, 'w') as f:
        f.write(text)
    if group:
        shutil.chown(path, group=group)
    os.chmod(path, mode)


def create_log():
    # de map is ook de logmap van P1Monitor zelf (p1mon:p1mon 775), PHP (www-data) zit in groep p1mon.
    if not os.path.isdir(LOG_DIR):
        os.makedirs(LOG_DIR)
        shutil.chown(LOG_DIR, user='p1mon', group='p1mon')
        os.chmod(LOG_DIR, 0o775)
    with open(LOG_FILE, 'a'): # bestaande regels blijven staan.
        pass
    shutil.chown(LOG_FILE, user='www-data', group='p1mon') # p1mon schrijft bij logrotate.
    os.chmod(LOG_FILE, 0o660)


def main():
    password = os.environ.get('WEB_AUTH_PASSWORD', '')
    if not password:
        disable()
        print('Web authentication disabled (WEB_AUTH_PASSWORD not set)')
        return

    user   = os.environ.get('WEB_AUTH_USER') or 'admin'
    prefix = os.environ.get('PROXYPATH', '').strip('/')
    prefix = '/' + prefix if prefix else ''

    if len(password.encode()) > MAX_LENGTH:
        sys.exit('WEB_AUTH_PASSWORD may not be longer than %d bytes' % MAX_LENGTH)
    if len(password.encode()) < MIN_LENGTH:
        print('WAARSCHUWING: WEB_AUTH_PASSWORD is korter dan %d tekens en daardoor makkelijker te raden, '
              'gebruik een langer wachtwoord als P1 Monitor vanaf internet bereikbaar is' % MIN_LENGTH)
    if not re.fullmatch(r'[A-Za-z0-9._@-]{1,64}', user):
        sys.exit('WEB_AUTH_USER may only contain letters, digits and . _ @ -')
    if not re.fullmatch(r'(/[A-Za-z0-9._/-]+)?', prefix):
        sys.exit('PROXYPATH contains characters that are not allowed')
    try:
        hours = int(os.environ.get('WEB_AUTH_SESSION_HOURS') or 12)
    except ValueError:
        sys.exit('WEB_AUTH_SESSION_HOURS must be a number')
    if not 1 <= hours <= 720:
        sys.exit('WEB_AUTH_SESSION_HOURS must be between 1 and 720')

    config = {
        'user'    : user,
        'hash'    : bcrypt.hashpw(password.encode(), bcrypt.gensalt(10)).decode(),
        'secret'  : secrets.token_hex(32), # nieuw bij elke start, oude sessies vervallen.
        'lifetime': hours * 3600,
        'prefix'  : prefix,
        'timezone': os.environ.get('TZ') or 'Europe/Amsterdam',
        'log'     : LOG_FILE,
    }
    create_log()
    os.makedirs(RUN_DIR, exist_ok=True)
    shutil.chown(RUN_DIR, group='www-data')
    os.chmod(RUN_DIR, 0o750)
    write(RUN_DIR + '/auth.json', json.dumps(config), 0o640, group='www-data')

    os.makedirs(SERVER_DIR, exist_ok=True)
    write(SERVER_DIR + '/server.conf',
          SERVER_TEMPLATE.replace('@SOCKET@', PHP_SOCKET).replace('@PREFIX@', prefix), 0o644)
    write(HTTP_CONF, HTTP_TEMPLATE, 0o644)
    print('Web authentication enabled for user ' + user)


if __name__ == '__main__':
    main()
