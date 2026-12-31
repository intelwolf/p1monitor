<?php
// gedeelde functies voor de webauthenticatie, los van de PHP sessies van P1Monitor.
const AUTH_CONFIG = '/run/p1mon-auth/auth.json';
const AUTH_COOKIE = 'p1mon_auth';
const AUTH_LOG_MAX_BYTES = 5 * 1024 * 1024; // daarna naar .1, ook zonder logrotate begrensd.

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

// alleen afdrukbare tekens, zodat invoer van buiten geen regels in het log kan vervalsen.
function auth_log_value( $value ) {
    return substr( preg_replace( '/[^A-Za-z0-9._@:, \-]/', '?', (string) $value ), 0, 64 );
}

// een regel per inlogpoging, het wachtwoord wordt nooit gelogd.
function auth_log( $c, $result, $user, $via ) {
    try {
        $zone = new DateTimeZone( $c['timezone'] ?? 'Europe/Amsterdam' );
    } catch ( Exception $e ) {
        $zone = new DateTimeZone( 'UTC' );
    }
    $line = ( new DateTime( 'now', $zone ) )->format( 'Y-m-d H:i:s' ) . ' ' . $result
          . ' gebruiker="' . auth_log_value( $user ) . '"'
          . ' ip=' . auth_log_value( $_SERVER['REMOTE_ADDR'] ?? '?' );
    if ( ! empty( $_SERVER['HTTP_X_FORWARDED_FOR'] ) ) { // door de client te vervalsen zonder reverse proxy.
        $line .= ' forwarded_for="' . auth_log_value( $_SERVER['HTTP_X_FORWARDED_FOR'] ) . '"';
    }
    $line .= ' via=' . $via . "\n";

    $file = $c['log'] ?? '';
    clearstatcache();
    if ( $file !== '' && @filesize( $file ) > AUTH_LOG_MAX_BYTES && @rename( $file, $file . '.1' ) ) {
        @touch( $file );
        @chgrp( $file, 'p1mon' );
        @chmod( $file, 0660 );
    }
    if ( $file === '' || @file_put_contents( $file, $line, FILE_APPEND | LOCK_EX ) === false ) {
        error_log( 'p1mon web login: ' . $line ); // lukt het bestand niet, dan in het log van de webserver.
    }
}
