<?php
// loginpagina, zonder externe bestanden omdat verder alles afgeschermd is.
require __DIR__ . '/lib.php';
$c = auth_config();

header( 'Cache-Control: no-store' );
header( 'X-Frame-Options: DENY' );
header( 'X-Content-Type-Options: nosniff' );
header( 'Referrer-Policy: same-origin' );
header( "Content-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'" );

if ( str_ends_with( (string) parse_url( $_SERVER['REQUEST_URI'], PHP_URL_PATH ), '/auth/logout' ) ) {
    auth_set_cookie( '', time() - 3600 );
    header( 'Location: ' . $c['prefix'] . '/auth/login', true, 302 );
    exit;
}

// alleen een pad op deze server is als doel toegestaan.
$next = $_POST['next'] ?? '';
if ( ! is_string( $next ) || $next === '' ) {
    // nginx geeft next= niet ge-encodeerd door, alles erachter hoort bij het doel.
    $query = $_SERVER['QUERY_STRING'] ?? '';
    $next  = str_starts_with( $query, 'next=' ) ? substr( $query, 5 ) : '';
}
if ( ! preg_match( '#^/(?![/\\\\])[^\\\\\x00-\x20\x7f]*$#', $next ) || str_contains( $next, '/auth/' ) ) {
    $next = '/';
}
if ( $c['prefix'] !== '' && ! str_starts_with( $next, $c['prefix'] . '/' ) ) {
    $next = $c['prefix'] . $next;
}

$failed = false;
if ( $_SERVER['REQUEST_METHOD'] === 'POST' ) {
    $user     = is_string( $_POST['user'] ?? null ) ? $_POST['user'] : '';
    $password = is_string( $_POST['password'] ?? null ) ? $_POST['password'] : '';
    if ( auth_password_ok( $c, $user, $password ) ) {
        $expires = time() + (int) $c['lifetime'];
        auth_set_cookie( auth_token( $c, $expires ), $expires );
        auth_log( $c, 'INFO', 'Inloggen gelukt,', $user, 'loginpagina' );
        header( 'Location: ' . $next, true, 303 );
        exit;
    }
    $failed = true;
    auth_log( $c, 'WARNING', 'Inloggen mislukt,', $user, 'loginpagina' );
}
?>
<!doctype html>
<html lang="nl">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>P1 Monitor - inloggen</title>
<style>
:root { --bg:#eef1f2; --card:#fff; --text:#384042; --muted:#6e797c; --line:#d5dadb; --accent:#f2ba0f; --error:#b3261e; }
@media (prefers-color-scheme: dark) { :root { --bg:#16191a; --card:#222728; --text:#e8ebec; --muted:#9aa4a7; --line:#3a4143; --error:#ff8a80; } }
* { box-sizing: border-box; }
body { margin:0; min-height:100vh; display:flex; align-items:center; justify-content:center; padding:16px;
       background:var(--bg); color:var(--text); font-family: Roboto, system-ui, -apple-system, "Segoe UI", sans-serif; }
main { width:100%; max-width:360px; background:var(--card); border-top:4px solid var(--accent); border-radius:8px;
       padding:32px 28px; box-shadow:0 8px 30px rgba(0,0,0,.12); }
h1 { margin:0 0 4px; font-size:1.5rem; }
p  { margin:0 0 24px; color:var(--muted); }
label { display:block; margin:0 0 6px; font-size:.9rem; }
input { width:100%; margin:0 0 16px; padding:11px 12px; font-size:1rem; color:var(--text); background:transparent;
        border:1px solid var(--line); border-radius:5px; }
input:focus, button:focus-visible { outline:2px solid var(--accent); outline-offset:1px; }
button { width:100%; padding:12px; font-size:1rem; font-weight:700; color:#222; background:var(--accent);
         border:0; border-radius:5px; cursor:pointer; }
.error { color:var(--error); margin:0 0 16px; }
</style>
</head>
<body>
<main>
    <h1>P1 Monitor</h1>
    <p>Log in om verder te gaan</p>
    <?php if ( $failed ) { ?><div class="error" role="alert">Gebruikersnaam of wachtwoord is onjuist.</div><?php } ?>
    <form method="post" action="">
        <input type="hidden" name="next" value="<?php echo htmlspecialchars( $next, ENT_QUOTES ); ?>">
        <label for="user">Gebruikersnaam</label>
        <input id="user" name="user" type="text" autocomplete="username" autocapitalize="none" required autofocus>
        <label for="password">Wachtwoord</label>
        <input id="password" name="password" type="password" autocomplete="current-password" required>
        <button type="submit">Inloggen</button>
    </form>
</main>
</body>
</html>
