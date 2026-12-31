<?php
// wordt door nginx (auth_request) voor elk verzoek aangeroepen: 204 is toegang, 401 niet.
require __DIR__ . '/lib.php';
$c = auth_config();
$token = $_COOKIE[AUTH_COOKIE] ?? '';
$ok = is_string( $token ) && auth_token_ok( $c, $token );
if ( ! $ok && isset( $_SERVER['PHP_AUTH_USER'] ) ) { // Basic auth voor API clients.
    $ok = auth_password_ok( $c, $_SERVER['PHP_AUTH_USER'], $_SERVER['PHP_AUTH_PW'] ?? '' );
    if ( ! $ok ) { // gelukte API verzoeken niet, die zouden het log vullen.
        auth_log( $c, 'WARNING', 'Inloggen mislukt,', $_SERVER['PHP_AUTH_USER'], 'api' );
    }
}
http_response_code( $ok ? 204 : 401 );
