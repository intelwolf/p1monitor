<?php
// gedeelde functies voor de webauthenticatie, los van de PHP sessies van P1Monitor.
const AUTH_CONFIG = '/run/p1mon-auth/auth.json';
const AUTH_COOKIE = 'p1mon_auth';
// zelfde grootte en aantal als de logbestanden van de Python scripts (logger.py).
const AUTH_LOG_MAX_BYTES = 1024000;
const AUTH_LOG_BACKUPS   = 3;

function auth_config() {
    $c = json_decode( (string) @file_get_contents( AUTH_CONFIG ), true );
    if ( ! is_array( $c ) || empty( $c['user'] ) || empty( $c['hash'] ) || empty( $c['secret'] ) ) {
        http_response_code( 500 ); // geen configuratie, nooit toegang geven.
        exit;
    }
    return $c;
}

function auth_password_ok( $c, $user, $password ) {
    $password_ok = password_verify( (string) $password, $c['hash'] ); // altijd uitvoeren, gelijke looptijd.
    return hash_equals( $c['user'], (string) $user ) && $password_ok;
}

function auth_token( $c, $expires ) {
    return $expires . '.' . hash_hmac( 'sha256', $c['user'] . '|' . $expires, $c['secret'] );
}

function auth_token_ok( $c, $token ) {
    $expires = (int) explode( '.', (string) $token )[0];
    return $expires > time() && hash_equals( auth_token( $c, $expires ), (string) $token );
}

function auth_set_cookie( $value, $expires ) {
    $https = ( $_SERVER['HTTPS'] ?? '' ) === 'on' || ( $_SERVER['HTTP_X_FORWARDED_PROTO'] ?? '' ) === 'https';
    setcookie( AUTH_COOKIE, $value, array( 'expires' => $expires, 'path' => '/', 'secure' => $https,
        'httponly' => true, 'samesite' => 'Lax' ) );
}

// alleen veilige tekens en geen spaties: de logweergave splitst op " - " en mag niet te misleiden zijn.
function auth_log_value( $value ) {
    return substr( preg_replace( '/[^A-Za-z0-9._@:,\-]/', '?', str_replace( ' ', '', (string) $value ) ), 0, 64 );
}

// een regel per inlogpoging in het formaat van logger.py, zodat config-log.php het kan lezen:
// 2026-12-31 14:05:12,123 - P1Weblogin - WARNING - tekst
// Het wachtwoord wordt nooit gelogd.
function auth_log( $c, $level, $text, $user, $via ) {
    try {
        $zone = new DateTimeZone( $c['timezone'] ?? 'Europe/Amsterdam' );
    } catch ( Exception $e ) {
        $zone = new DateTimeZone( 'UTC' );
    }
    $message = $text . ' gebruiker="' . auth_log_value( $user ) . '" ip=' . auth_log_value( $_SERVER['REMOTE_ADDR'] ?? '?' );
    if ( ! empty( $_SERVER['HTTP_X_FORWARDED_FOR'] ) ) { // door de client te vervalsen zonder reverse proxy.
        $message .= ' forwarded_for="' . auth_log_value( $_SERVER['HTTP_X_FORWARDED_FOR'] ) . '"';
    }
    $line = ( new DateTime( 'now', $zone ) )->format( 'Y-m-d H:i:s,v' ) . ' - P1Weblogin - ' . $level
          . ' - ' . $message . ' via=' . $via . "\n";

    $file = $c['log'] ?? '';
    clearstatcache();
    if ( $file !== '' && @filesize( $file ) > AUTH_LOG_MAX_BYTES ) {
        for ( $i = AUTH_LOG_BACKUPS - 1; $i >= 1; $i-- ) {
            @rename( $file . '.' . $i, $file . '.' . ( $i + 1 ) );
        }
        if ( @rename( $file, $file . '.1' ) ) {
            @touch( $file );
            @chgrp( $file, 'p1mon' );
            @chmod( $file, 0660 );
        }
    }
    if ( $file === '' || @file_put_contents( $file, $line, FILE_APPEND | LOCK_EX ) === false ) {
        error_log( $line ); // lukt het bestand niet, dan in het log van de webserver.
    }
}
