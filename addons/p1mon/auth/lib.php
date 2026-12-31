<?php
// gedeelde functies voor de webauthenticatie, los van de PHP sessies van P1Monitor.
const AUTH_CONFIG = '/run/p1mon-auth/auth.json';
const AUTH_COOKIE = 'p1mon_auth';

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
