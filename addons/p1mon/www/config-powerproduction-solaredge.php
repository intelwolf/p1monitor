<?php
session_start(); #must be here for every page using login
include_once '/p1mon/www/util/auto_logout.php';
include_once '/p1mon/www/util/page_header.php';
include_once '/p1mon/www/util/p1mon-util.php';
include_once '/p1mon/www/util/menu_control.php';
include_once '/p1mon/www/util/p1mon-password.php';
include_once '/p1mon/www/util/config_buttons.php';
include_once '/p1mon/www/util/config_read.php';
include_once '/p1mon/www/util/textlib.php';
include_once '/p1mon/www/util/div_err_succes.php';
include_once '/p1mon/www/util/pageclock.php';
include_once '/p1mon/www/util/config_page_menu_header_powerproduction.php';

#print_r($_POST);
loginInit();
passwordSessionLogoutCheck();

$noInetCheck = isInternetIPAllowed();
$localip     = validLocalIpAdress(getClientIP());
//$localip        = False;
//$noInetCheck    = False;
if( $localip == False ){ 
        if( $noInetCheck == False ) {
            die();
        }
}

$sw_off   = strIdx( 193 );
$sw_on    = strIdx( 192 );

$err_cnt  = -1;
$err_str  = '';
$key_seed = 'solaredgeapikey';
$oauth_seed = 'solaredgeoauth'; // SolarEdge API v2: seed of the encrypted OAuth client secret

// SolarEdge API v2: set a config item. The row is created when the database does not have it yet.
function solarConfigSet( $id, $value, $label ) {
    $id   = intval( $id );
    $v    = SQLite3::escapeString( (string) $value );
    $l    = SQLite3::escapeString( (string) $label );
    $err  = updateConfigDb( "insert or ignore into config (ID, PARAMETER, LABEL) values (" . $id . ", '" . $v . "', '" . $l . "')" );
    $err += updateConfigDb( "update config set parameter = '" . $v . "' where ID = " . $id );
    return $err > 0 ? 1 : 0;
}

function oauthValidClientId( $v ) {
    return preg_match( '/^[A-Za-z0-9._~-]{1,200}$/', (string) $v ) === 1;
}

function oauthValidRedirect( $v ) {
    return preg_match( '#^https?://[^\s\'"<>\\\\]{1,300}$#i', (string) $v ) === 1;
}

// The address that SolarEdge redirects to after the login holds code= and site_id=. Only those two
// values are used, as 'code|site id'. Returns false when there is no valid code.
function oauthParsePastedUrl( $text ) {
    $text  = trim( (string) $text );
    $pos   = strpos( $text, '?' );
    $query = ( $pos !== false ) ? substr( $text, $pos + 1 ) : ltrim( $text, '?' );
    $query = preg_replace( '/#.*$/', '', $query );
    parse_str( $query, $p );
    $code = ( isset( $p['code'] )    && is_string( $p['code'] ) )    ? $p['code']    : '';
    $site = ( isset( $p['site_id'] ) && is_string( $p['site_id'] ) ) ? $p['site_id'] : '';
    if ( preg_match( '/^[A-Za-z0-9._~-]{10,300}$/', $code ) !== 1 ) return false;
    if ( $site !== '' && preg_match( '/^[0-9]{1,15}$/', $site ) !== 1 ) return false;
    return $code . '|' . $site;
}

function oauthLoginUrl( $client_id, $redirect ) {
    if ( ! oauthValidClientId( $client_id ) || ! oauthValidRedirect( $redirect ) ) return '';
    return 'https://connect.solaredge.com/authorize?client_id=' . rawurlencode( $client_id ) . '&scope=SITE_DATA&redirect_uri=' . rawurlencode( $redirect );
}

// options of a select with numbers, 0 is shown as the text of $zero_text when given
function selectorNumbers( $values, $selected, $suffix, $zero_text ) {
    foreach ( $values as $v ) {
        $sel  = ( intval( $v ) === intval( $selected ) ) ? ' selected="selected"' : '';
        $text = ( $v == 0 && $zero_text !== '' ) ? $zero_text : $v . ' ' . $suffix;
        echo '<option value="' . intval( $v ) . '"' . $sel . '>' . htmlspecialchars( $text );
    }
}

// SET API KEY
if ( isset($_POST["SE_API_key"]) ) { 
    #echo "<br>processing</br>\n";

        if ( $err_cnt == -1 ) $err_cnt=0;

        $input = preg_replace( '/[\x00-\x1F\x7F]/u', '', $_POST["SE_API_key"] );
        $crypto_api_key = encodeString ( $input, $key_seed );
       
        if ( updateConfigDb("update config set parameter = '".$crypto_api_key."' where ID = 139")) $err_cnt += 1;
        if ( updateConfigDb("update config set parameter = '1' where ID = 144")) $err_cnt += 1;

        // remove on 2021-06-01 so the API key kan be erased.
        //if ( strlen(trim($_POST["SE_API_key"])) == 0 ) { # to prevent error on a empty input
        //header('Location: '.$_SERVER['PHP_SELF']);
        //die;
        //}
}

// SOLAREDGE API V2 OAUTH. Client ID, client secret and redirect URI are saved. When the address that
// SolarEdge redirected to is pasted, the Watchdog is triggered (config item 905) to swap the code for
// tokens, write the token file and read the site. The client secret is erased after the connection.
if ( isset( $_POST["SE_oauth_client_id"] ) || isset( $_POST["SE_oauth_redirect"] ) || isset( $_POST["SE_oauth_secret"] ) || isset( $_POST["SE_oauth_pasted"] ) ) {
    if ( $err_cnt == -1 ) $err_cnt = 0;

    $o_client = isset( $_POST["SE_oauth_client_id"] ) ? trim( $_POST["SE_oauth_client_id"] ) : trim( (string) config_read( 901 ) );
    $o_redir  = isset( $_POST["SE_oauth_redirect"] )  ? trim( $_POST["SE_oauth_redirect"] )  : trim( (string) config_read( 903 ) );
    $o_secret = isset( $_POST["SE_oauth_secret"] )    ? preg_replace( '/[\x00-\x1F\x7F]/u', '', $_POST["SE_oauth_secret"] ) : '';
    $o_pasted = isset( $_POST["SE_oauth_pasted"] )    ? trim( $_POST["SE_oauth_pasted"] ) : '';

    if ( ( $o_client !== '' && ! oauthValidClientId( $o_client ) ) || ( $o_redir !== '' && ! oauthValidRedirect( $o_redir ) ) || strlen( (string) $o_secret ) > 300 ) {
        $err_cnt += 1;
        $err_str  = strIdx( 830 );
    } else {
        $err_cnt += solarConfigSet( 901, $o_client, 'SolarEdge API V2 OAuth client ID.' );
        $err_cnt += solarConfigSet( 903, $o_redir,  'SolarEdge API V2 OAuth redirect URI.' );
        if ( $o_secret !== '' ) {
            $o_crypto = encodeString( $o_secret, $oauth_seed );
            if ( strlen( trim( (string) $o_crypto ) ) == 0 ) {
                $err_cnt += 1;
            } else {
                $err_cnt += solarConfigSet( 902, $o_crypto, 'SolarEdge API V2 OAuth client secret, versleuteld en tijdelijk.' );
            }
        }
        if ( $o_pasted !== '' ) {
            $o_code = oauthParsePastedUrl( $o_pasted );
            if ( $o_code === false ) {
                $err_cnt += 1;
                $err_str  = strIdx( 832 );
            } elseif ( $o_client === '' || $o_redir === '' || ( $o_secret === '' && trim( (string) config_read( 902 ) ) === '' ) ) {
                $err_cnt += 1;
                $err_str  = strIdx( 831 );
            } else {
                $err_cnt += solarConfigSet( 904, $o_code, 'SolarEdge API V2 OAuth autorisatiecode en site id, tijdelijk (code|site id).' );
                $err_cnt += solarConfigSet( 905, '1',     'SolarEdge API V2 OAuth koppeling uitvoeren (1/0).' );
            }
        }
    }
}

// SAVE THE SITE DATA STRUCTURE, LIKE SITE ID's, ACTIVE, DELETE, etc. 
if ( isset($_POST["solar_edge_config"]) ) { 
    if ( strlen( trim( $_POST["solar_edge_config"]) ) > 30) {
        if ( updateConfigDb("update config set parameter = '" . SQLite3::escapeString( $_POST["solar_edge_config"] ) . "' where ID = 140") ) $err_cnt += 1;
    }
}

if ( isset($_POST[ "fs_rb_solaredge_active" ]) ) {
    if ( $err_cnt == -1 ) $err_cnt=0;
    if ( $_POST[ "fs_rb_solaredge_active" ] == '1' ) {
        if ( updateConfigDb("update config set parameter = '1' where ID = 141") ) $err_cnt += 1;
    } else {
        if ( updateConfigDb("update config set parameter = '0' where ID = 141") ) $err_cnt += 1;
    }
}

// SOLAREDGE API V2: number of days to reload, poll interval and lean mode. These are written before the reload
// flag (config item 142) because the Watchdog reads the number of days when it sees that flag.
if ( isset( $_POST["solaredge_reload_days"] ) ) {
    if ( $err_cnt == -1 ) $err_cnt = 0;
    // only digits: intval() would turn junk into 0, and 0 is the most expensive option (everything).
    $days = ctype_digit( (string) $_POST["solaredge_reload_days"] ) ? intval( $_POST["solaredge_reload_days"] ) : -1;
    if ( in_array( $days, array( 0, 31, 90, 180, 365 ), true ) ) {
        $err_cnt += solarConfigSet( 907, strval( $days ), 'SolarEdge herlaad aantal dagen, 0 is alles (veel API credits).' );
    } else {
        $err_cnt += 1;
    }
}

if ( isset( $_POST["solaredge_poll_interval"] ) ) {
    if ( $err_cnt == -1 ) $err_cnt = 0;
    $interval = ctype_digit( (string) $_POST["solaredge_poll_interval"] ) ? intval( $_POST["solaredge_poll_interval"] ) : -1;
    if ( in_array( $interval, array( 30, 45, 60, 90, 120, 180, 240, 360, 720 ), true ) ) {
        $err_cnt += solarConfigSet( 908, strval( $interval ), 'SolarEdge API poll interval in minuten.' );
    } else {
        $err_cnt += 1;
    }
}

if ( isset( $_POST["fs_rb_solaredge_lean"] ) ) {
    if ( $err_cnt == -1 ) $err_cnt = 0;
    $lean = ( $_POST["fs_rb_solaredge_lean"] == '1' ) ? '1' : '0';
    $err_cnt += solarConfigSet( 909, $lean, 'SolarEdge API lean modus, alleen kwartier en dag data van de API (1/0).' );
}

if ( isset($_POST[ "fs_rb_solaredge_reload" ]) ) {
    if ( $err_cnt == -1 ) $err_cnt=0;
    if ( $_POST[ "fs_rb_solaredge_reload" ] == '1' ) {
        if ( updateConfigDb("update config set parameter = '1' where ID = 142") ) $err_cnt += 1;
    } else {
        if ( updateConfigDb("update config set parameter = '0' where ID = 142") ) $err_cnt += 1;
    }
}

if ( isset($_POST[ "fs_rb_solaredge_reconfig" ]) ) {
    if ( $err_cnt == -1 ) $err_cnt=0;
    if ( $_POST[ "fs_rb_solaredge_reconfig" ] == '1' ) {
        if ( updateConfigDb("update config set parameter = '1' where ID = 145") ) $err_cnt += 1;
    } else {
        if ( updateConfigDb("update config set parameter = '0' where ID = 145") ) $err_cnt += 1;
    }
}

if ( isset($_POST[ "fs_rb_smart_api" ]) ) {
    if ( $err_cnt == -1 ) $err_cnt=0;
    if ( $_POST[ "fs_rb_smart_api" ] == '1' ) {
        if ( updateConfigDb("update config set parameter = '1' where ID = 146") ) $err_cnt += 1;
    } else {
        if ( updateConfigDb("update config set parameter = '0' where ID = 146") ) $err_cnt += 1;
    }
}

if ( isset($_POST[ "tariff" ]) ) {
    if ( $err_cnt == -1 ) $err_cnt=0;
    if ( strlen( trim( $_POST["tariff"]) ) < 2 ) {
        if ( updateConfigDb("update config set parameter = '" . SQLite3::escapeString( $_POST["tariff"] ) . "' where ID = 143") ) $err_cnt += 1;
    }
}


if ( isset($_POST[ "fs_rb_solaredge_factory" ]) ) {
    if ( $err_cnt == -1 ) $err_cnt=0;
    if ( $_POST[ "fs_rb_solaredge_factory" ] == '1' ) {
        if ( updateConfigDb("update config set parameter = '1' where ID = 149") ) $err_cnt += 1;
    } else {
        if ( updateConfigDb("update config set parameter = '0' where ID = 149") ) $err_cnt += 1;
    }
}


function selectorTariffMode( $mode ) {
    $s0=$s1=$s2=0;

    switch ( $mode ) {
        case 0: 
            $s0= 'selected=\"selected\"';
            break;
        case 1: 
            $s1= 'selected=\"selected\"';
            break;
        case 2: 
            $s2= 'selected=\"selected\"';
            break;
    }

    echo '<option '. $s0 . ' value=0>'.strIdx( 165 );
    echo '<option '. $s1 . ' value=1>'.strIdx( 166 );
    echo '<option '. $s2 . ' value=2>'.strIdx( 167 );
}

// values for the SolarEdge API v2 part of the form
$oauth_client_id   = htmlspecialchars( (string) config_read( 901 ), ENT_QUOTES );
$oauth_redirect    = htmlspecialchars( (string) config_read( 903 ), ENT_QUOTES );
$oauth_login_url   = oauthLoginUrl( trim( (string) config_read( 901 ) ), trim( (string) config_read( 903 ) ) );
// status line: config item 906 is 'time|OK|site 123' or 'time|ERROR|text', written by P1SolarEdgeSetup.py --oauthexchange
$oauth_result_raw   = explode( '|', (string) config_read( 906 ), 3 );
$oauth_status_class = '';
$oauth_status_text  = strIdx( 843 );
if ( count( $oauth_result_raw ) >= 2 && $oauth_result_raw[0] !== '' ) {
    $oauth_extra = ( isset( $oauth_result_raw[2] ) && $oauth_result_raw[2] !== '' ) ? ' - ' . $oauth_result_raw[2] : '';
    if ( $oauth_result_raw[1] === 'OK' ) {
        $oauth_status_class = 'color-ok';
        $oauth_status_text  = '&#10003; ' . strIdx( 844 ) . ' - ' . htmlspecialchars( $oauth_result_raw[0] . $oauth_extra, ENT_QUOTES );
    } else {
        $oauth_status_class = 'color-error';
        $oauth_status_text  = '&#10007; ' . strIdx( 845 ) . ' - ' . htmlspecialchars( $oauth_result_raw[0] . $oauth_extra, ENT_QUOTES );
    }
}
$lean_mode         = config_read( 909 );
if ( $lean_mode === null || $lean_mode === '' ) $lean_mode = 1;
$poll_interval     = config_read( 908 );
if ( $poll_interval === null || $poll_interval === '' ) $poll_interval = 60;
$reload_days       = config_read( 907 );
if ( $reload_days === null || $reload_days === '' ) $reload_days = 90;

?>
<!doctype html>
<html lang="nl">
<head>
<meta name="robots" content="noindex">
<title>Solar Edge API configuratie</title>
<meta http-equiv="Content-Type" content="text/html; charset=utf-8"/>
<link rel="shortcut icon" type="image/x-icon" href="/favicon.ico">
<link type="text/css" rel="stylesheet" href="./css/p1mon.css" />
<link type="text/css" rel="stylesheet" href="./font/roboto/roboto.css"/>
<link type="text/css" rel="stylesheet" href="./css/p1mon-1-tabulator.css" >

<script defer src="./font/awsome/js/all.js"></script>
<script       src="./js/jquery.min.js"></script>
<script       src="./js/p1mon-util.js"></script>
<script       src="./js/tabulator-dist/js/tabulator.min.js"></script>

</head>
<body>
<script>
var initloadtimer;

var site_id    = '<?php echo strIdx( 168 );?>'
var db_index   = '<?php echo strIdx( 169 );?>'
var start_date = '<?php echo strIdx( 170 );?>'
var end_date   = '<?php echo strIdx( 171 );?>'
var active     = '<?php echo strIdx( 172 );?>'
var erease     = '<?php echo strIdx( 173 );?>'

// this var signals if the update of the config is allowed.
// this to prevent that when changing values that the user
// input is lost. After a post the update will be reset
// only used for the solar config of the id's'active, delete status
var readConfigIsActive = true;

function readJsonApiConfig( id ){ 
    $.getScript( "/api/v1/configuration/" + id, function( data, textStatus, jqxhr ) {
      try {
        var jsondata = JSON.parse(data); 
        //console.log( jsondata[0][1] ) // index 1 is the payload. 
        //return jsondata[0][1];
        site_list_table.replaceData( jsondata[0][1] )
      } catch(err) {}
   });
}

function readJsonApiStatus(){ 
    $.getScript( "./api/v1/status", function( data, textStatus, jqxhr ) {
      try {
        var jsonarr = JSON.parse(data); 
        for (var j=0;  j<jsonarr.length; j++){   
                switch(jsonarr[j][0]) {
                    case 111:
                        $('#api_succes_timestamp').text( jsonarr[j][1] );
                        break;
                    case 112:
                        $('#api_failed_timestamp').text( jsonarr[j][1] );
                        break; 
            }
        }
      } catch(err) {
          console.log( err );
      }
   });
}

// ###########################################################################
// SolarEdge API v2: every API request costs one credit, the free licence    #
// has 2000 credits a month. These are estimates, the same numbers that the  #
// reader and the setup script (--reloadsites --dryrun) work with.           #
// ###########################################################################
var txt_credits = '<?php echo strIdx( 822 );?>';
var txt_warning = '<?php echo strIdx( 829 );?>';
var txt_confirm = '<?php echo strIdx( 834 );?>';
var txt_go_on   = '<?php echo strIdx( 835 );?>';
var txt_oauth_ok   = '<?php echo strIdx( 844 );?>';
var txt_oauth_fail = '<?php echo strIdx( 845 );?>';
var txt_cr_of      = <?php echo json_encode( html_entity_decode( strIdx( 855 ), ENT_QUOTES, 'UTF-8' ) );?>;
var txt_cr_enough  = <?php echo json_encode( html_entity_decode( strIdx( 851 ), ENT_QUOTES, 'UTF-8' ) );?>;
var txt_cr_short   = <?php echo json_encode( html_entity_decode( strIdx( 852 ), ENT_QUOTES, 'UTF-8' ) );?>;
var txt_cr_empty   = <?php echo json_encode( html_entity_decode( strIdx( 853 ), ENT_QUOTES, 'UTF-8' ) );?>;
var txt_cr_updated = <?php echo json_encode( html_entity_decode( strIdx( 857 ), ENT_QUOTES, 'UTF-8' ) );?>;

function solarEdgeSites() {
    var rows = [], count = 0, first = null;
    try { rows = site_list_table.getData(); } catch (err) {}
    for ( var i = 0; i < rows.length; i++ ) {
        if ( rows[i]['SITE_ACTIVE'] === false || rows[i]['DB_DELETE'] === true ) continue;
        count++;
        var d = new Date( String( rows[i]['START_DATE'] ) + 'T00:00:00' );
        if ( !isNaN( d.getTime() ) && ( first === null || d < first ) ) first = d;
    }
    return { count: count, start: first };
}

// number of polls a day. With smart updates on the reader polls from 06:05 until 21:59 and once more at 21:50.
function pollsPerDay( interval, smart ) {
    if ( !smart ) return Math.floor( 1440 / interval );
    var n = 0, t = 6 + 5 / 60, last = 0;
    while ( Math.floor( t + 1e-9 ) <= 21 ) { n++; last = t; t += interval / 60; }
    if ( last < 21 + 50 / 60 - 1e-9 ) n++;
    return n;
}

function creditsPerMonth( interval, lean, smart, sites ) {
    if ( !lean && interval < 240 ) interval = 240;      // the reader does that too
    var polls  = pollsPerDay( interval, smart );
    var perDay = lean ? ( 2 * polls + 2 ) : Math.round( 8.6 * polls );
    return 30 * perDay * Math.max( sites, 1 );
}

// requests for one site, 0 days is everything the retention allows (hours 1096 days, 15 minutes 31 days)
function reloadCredits( days, start ) {
    var D     = Math.max( 1, Math.ceil( ( new Date().getTime() - start.getTime() ) / 86400000 ) );
    var nDay  = ( days === 0 ) ? D : Math.min( days, D );
    var nHour = Math.min( ( days === 0 ) ? 1096 : days, 1096, D );
    var nMin  = Math.min( ( days === 0 ) ? 31 : days, 31, D );
    return 1 + Math.ceil( D / 1000 )                      // year, month
             + Math.ceil( nDay / 28 ) + Math.floor( nDay / 365 ) + 1   // day
             + nHour + Math.ceil( nHour / 30 )            // hour
             + 2 * nMin + 2                               // 15 minutes
             + 1;                                         // site details
}

function roundTen( x ) { return Math.round( x / 10 ) * 10; }

function updateEstimates() {
    var sites    = solarEdgeSites();
    var lean     = $('input[name=fs_rb_solaredge_lean]:checked').val() === '1';
    var smart    = $('input[name=fs_rb_smart_api]:checked').val() === '1';
    var interval = parseInt( $('#solaredge_poll_interval').val(), 10 );
    var days     = parseInt( $('#solaredge_reload_days').val(), 10 );

    if ( !isNaN( interval ) ) {
        var month = roundTen( creditsPerMonth( interval, lean, smart, sites.count ) );
        $('#solar_credit_month').text( '\u2248 ' + month + ' ' + txt_credits + ( month > 2000 ? ' - ' + txt_warning : '' ) );
        $('#solar_credit_month').toggleClass( 'color-warning', month > 2000 );
    }
    if ( !isNaN( days ) ) {
        if ( sites.start === null ) {
            $('#solar_credit_reload').text( '' );
        } else {
            var reload = roundTen( reloadCredits( days, sites.start ) * Math.max( sites.count, 1 ) );
            $('#solar_credit_reload').text( '\u2248 ' + reload + ' ' + txt_credits + ( reload > 2000 ? ' - ' + txt_warning : '' ) );
            $('#solar_credit_reload').toggleClass( 'color-warning', reload > 1000 );
        }
    }
}

// status of the last OAuth connection: 'time|OK|site 123' or 'time|ERROR|text', config item 906
function readOauthResult() {
    $.getScript( "/api/v1/configuration/906", function( data, textStatus, jqxhr ) {
        try {
            var parts = String( JSON.parse( data )[0][1] ).split('|');
            if ( parts.length >= 2 && parts[0] !== '' ) {
                var extra = parts.slice( 2 ).join('|');
                var line  = parts[0] + ( extra !== '' ? ' - ' + extra : '' );
                var good  = ( parts[1] === 'OK' );
                $('#oauth_status').text( ( good ? '\u2713 ' + txt_oauth_ok : '\u2717 ' + txt_oauth_fail ) + ' - ' + line );
                $('#oauth_status').toggleClass( 'color-ok', good );
                $('#oauth_status').toggleClass( 'color-error', !good );
            }
        } catch(err) {}
    });
}

// SolarEdge API credit balance, JSON in config item 910, written by the reader and the setup script.
function creditDate( text ) {
    var d = new Date( String( text ).replace( /\.\d+/, '' ) );
    if ( isNaN( d.getTime() ) ) return String( text ).substring( 0, 10 );
    return d.getFullYear() + '-' + ( '0' + ( d.getMonth() + 1 ) ).slice( -2 ) + '-' + ( '0' + d.getDate() ).slice( -2 );
}

function readCredits() {
    $.getScript( "/api/v1/configuration/910", function( data, textStatus, jqxhr ) {
        try {
            var c = JSON.parse( String( JSON.parse( data )[0][1] ) );
            var balance = c.remaining + ' ' + txt_cr_of + ' ' + c.allocated + ( c.tier ? ' (' + c.tier + ')' : '' );
            if ( c.overage > 0 ) balance += ', overage ' + c.overage;
            $('#credit_remaining').text( balance + ' - ' + txt_cr_updated + ' ' + c.updated );
            $('#credit_consumed').text( c.consumed );
            $('#credit_cycle').text( creditDate( c.cycleStart ) + ' - ' + creditDate( c.cycleEnd ) );

            var depletion = String( c.projectedDepletionDate ).substring( 0, 10 );
            var empty     = c.remaining <= 0;
            var short_of  = !empty && depletion !== '' && depletion < String( c.cycleEnd ).substring( 0, 10 );
            $('#credit_forecast').text( empty ? txt_cr_empty : ( short_of ? txt_cr_short + ' ' + depletion : txt_cr_enough ) );
            $('#credit_forecast').toggleClass( 'color-error', empty );
            $('#credit_forecast').toggleClass( 'color-warning', short_of );
            $('#credit_forecast').toggleClass( 'color-ok', !empty && !short_of );
        } catch(err) {} // nothing stored yet
    });
}

function LoadData() {
    clearTimeout(initloadtimer);

    if ( readConfigIsActive ) {
        readJsonApiConfig( 140 ); 
    }
    readJsonApiStatus();
    readOauthResult();
    readCredits();
    updateEstimates();
    initloadtimer = setInterval(function(){ LoadData();}, 1000 );
}

$(function () {

    toLocalStorage('config-powerproduction-menu',window.location.pathname);

    // ###################################
    // Build Tabulator list of log files #
    // ###################################
    site_list_table = new Tabulator("#siteid-list-table", {
        maxHeight:"100%",
        layout:"fitColumns",
        tooltips:true,
        tooltipGenerationMode:"hover",
        placeholder:"geen site id's gevonden.",
        clipboard:true,
        columns:[
            {title:site_id,    field:"ID",         width:104, sorter:"number",},
            {title:db_index,   field:"DB_INDEX",   width:98 },
            {title:start_date, field:"START_DATE", width:107, sorter:"string" },
            {title:end_date,   field:"END_DATE",   width:107, sorter:"string" },
            {title:active,   
                field:"SITE_ACTIVE", 
                width:79,
                tooltip: "<?php echo strIdx(101);?>" ,
                formatter:"tickCross", 
                formatterParams:{
                    allowEmpty:true,
                    allowTruthy:true,
                    crossElement:"<i class='far fa-pause-circle color-warning'></i>",
                    tickElement:"<i class='fas fa-check-square color-menu'></i>",
                },
                hozAlign:"center",
                cellClick:function(e, cell) { setDbAttributeActive( cell.getRow().getData().ID, cell, 'SITE_ACTIVE' ) } 
            },
            {title: erease,
                field:"DB_DELETE", 
                tooltip: "<?php echo strIdx(102);?>" ,
                formatter:"tickCross",
                formatterParams:{
                    allowEmpty:true,
                    allowTruthy:true,
                    crossElement:"<i class='fa-solid fa-trash-alt color-menu'></i>",
                    tickElement: "<i class='fa-solid fa-trash-alt color-warning'></i>",  
                },
                hozAlign: "center", 
                cellClick:function(e, cell) { setDbAttributeActive( cell.getRow().getData().ID, cell, 'DB_DELETE' ) } 
            },
        ],
    });

    LoadData();
    setTimeout( function() { hideStuff('busy_indicator');},9000);

    $('#solaredge_poll_interval, #solaredge_reload_days, input[name=fs_rb_solaredge_lean], input[name=fs_rb_smart_api]').on( 'change', updateEstimates );

    // a reload costs API credits, ask before it is started.
    $('#formvalues').on( 'submit', function() {
        if ( $('input[name=fs_rb_solaredge_reload]:checked').val() === '1' ) {
            var sites = solarEdgeSites();
            var days  = parseInt( $('#solaredge_reload_days').val(), 10 );
            if ( sites.start !== null && !isNaN( days ) ) {
                var credits = roundTen( reloadCredits( days, sites.start ) * Math.max( sites.count, 1 ) );
                return confirm( txt_confirm + ' ' + credits + ' ' + txt_credits + '. ' + txt_go_on );
            }
        }
        return true;
    });

});

function setDbAttributeActive( site_id, cell , attr ) {

    readConfigIsActive = false; // stop auto update when editing, see above.

    //console.log( "active row data for: " + site_id + " status = " + cell.getValue() );
    var data = site_list_table.getData();
    var i;
    for (i = 0; i < data.length; i++) {
        if ( data[i]['ID'] === site_id ) {
            data[i][ attr ] = !cell.getValue();
            site_list_table.replaceData( data );
            document.getElementById( "solar_edge_config").setAttribute( 'value', JSON.stringify( data ) );
            return
        }

    }
}

</script>

        <?php page_header();?>

        <div class="top-wrapper-2">
            <div class="content-wrapper pad-13">
                <!-- header 2 -->
                <?php pageclock(); ?>
            </div>
            <?php config_buttons(0);?>
            </div> <!-- end top wrapper-2 -->
                
                <div class="mid-section">
                        <div class="left-wrapper-config"> <!-- left block -->
                                <?php menu_control( 15 );?>
                        </div>
                        
                        <div id="right-wrapper-config"> <!-- right block -->
                            <!-- inner block right part of screen -->
                            <?php config_page_menu_header_powerproduction( 1 ); ?> 
                            <div id="right-wrapper-config-left">
                                <!-- start of content -->
                                <form name="formvalues" id="formvalues" method="POST">
                                            
                                    <style>
                                        .oauth-box .oauth-intro  { margin: 0 0 6px 0; }
                                        .oauth-box .oauth-status { margin: 8px 0 4px 0; font-weight: bold; }
                                        .oauth-box .oauth-step   { margin: 16px 0 4px 0; padding-top: 10px; border-top: 1px solid rgba(110,121,124,0.35); font-weight: bold; }
                                        .oauth-box .oauth-help   { margin: 2px 0 8px 0; font-size: 0.9em; }
                                        .oauth-box summary       { margin: 14px 0 0 0; padding-top: 10px; border-top: 1px solid rgba(110,121,124,0.35); font-weight: bold; cursor: pointer; }
                                        .oauth-box .oauth-first  { margin-top: 8px; padding-top: 0; border-top: none; }
                                        .oauth-box .oauth-row    { display: flex; align-items: center; margin: 6px 0; }
                                        .oauth-box .oauth-label  { width: 190px; flex: none; }
                                        .oauth-box .input-10     { width: 300px; }
                                        .oauth-box .oauth-link   { display: inline-block; margin: 4px 0; padding: 6px 12px; border: 1px solid; border-radius: 3px; text-decoration: none; }
                                    </style>
                                    <div class="frame-4-top">
                                            <span class="text-15"><?php echo strIdx( 809 );?></span>
                                    </div>
                                    <div class="frame-4-bot oauth-box">
                                            <div class="oauth-intro text-10"><?php echo strIdx( 816 );?></div>
                                            <div class="oauth-status text-10"><span id="oauth_status" class="<?php echo $oauth_status_class;?>"><?php echo $oauth_status_text;?></span></div>

                                            <details <?php if ( $oauth_status_class !== 'color-ok' ) { echo 'open'; } ?>>
                                            <summary class="text-10"><?php echo strIdx( 846 );?></summary>
                                            <div class="oauth-step oauth-first text-10"><?php echo strIdx( 836 );?></div>
                                            <div class="oauth-help text-10"><?php echo strIdx( 839 );?></div>
                                            <div class="oauth-row">
                                                <div class="oauth-label"><i class="pad-7 text-10 fas fa-id-card"></i><label class="text-10" for="SE_oauth_client_id"><?php echo strIdx( 810 );?></label></div>
                                                <input class="input-10 color-settings color-input-back" id="SE_oauth_client_id" name="SE_oauth_client_id" type="text" maxlength="200" autocomplete="off" value="<?php echo $oauth_client_id;?>">
                                            </div>
                                            <div class="oauth-row">
                                                <div class="oauth-label"><i class="pad-7 text-10 fas fa-lock"></i><label class="text-10" for="SE_oauth_secret"><?php echo strIdx( 811 );?></label></div>
                                                <input class="input-10 color-settings color-input-back" id="SE_oauth_secret" name="SE_oauth_secret" type="password" maxlength="300" autocomplete="new-password" value="">
                                                <span onclick="toggelPasswordVisibility('SE_oauth_secret')" class="pad-1 cursor-pointer"><i class="color-menu pad-7 fas fa-eye"></i></span>
                                            </div>
                                            <div class="oauth-row">
                                                <div class="oauth-label"><i class="pad-7 text-10 fas fa-link"></i><label class="text-10" for="SE_oauth_redirect"><?php echo strIdx( 812 );?></label></div>
                                                <input class="input-10 color-settings color-input-back" id="SE_oauth_redirect" name="SE_oauth_redirect" type="text" maxlength="300" autocomplete="off" value="<?php echo $oauth_redirect;?>">
                                            </div>

                                            <div class="oauth-step text-10"><?php echo strIdx( 837 );?></div>
                                            <div class="oauth-help text-10"><?php echo strIdx( 840 );?></div>
                                            <?php if ( $oauth_login_url !== '' ) { ?>
                                            <a id="oauth_login_link" class="oauth-link color-menu" href="<?php echo htmlspecialchars( $oauth_login_url, ENT_QUOTES );?>" target="_blank" rel="noopener noreferrer"><i class="fas fa-external-link-alt"></i>&nbsp;<?php echo strIdx( 813 );?></a>
                                            <?php } else { ?>
                                            <div id="oauth_login_hint" class="oauth-help text-10"><i class="pad-7 fas fa-info-circle"></i><?php echo strIdx( 841 );?></div>
                                            <?php } ?>

                                            <div class="oauth-step text-10"><?php echo strIdx( 838 );?></div>
                                            <div class="oauth-help text-10"><?php echo strIdx( 842 );?></div>
                                            <div class="oauth-row">
                                                <div class="oauth-label"><i class="pad-7 text-10 fas fa-paste"></i><label class="text-10" for="SE_oauth_pasted"><?php echo strIdx( 814 );?></label></div>
                                                <input class="input-10 color-settings color-input-back" id="SE_oauth_pasted" name="SE_oauth_pasted" type="text" maxlength="600" autocomplete="off" placeholder="https://...?code=..." value="">
                                            </div>
                                            </details>
                                            <p></p>
                                    </div>
                                    <p></p>

                                    <div class="frame-4-top">
                                            <span class="text-15"><?php echo strIdx( 158 );?></span><span id="busy_indicator" >&nbsp;&nbsp;&nbsp;<i class="fas fa-spinner fa-pulse fa-1x fa-fw"></i></span>
                                    </div>
                                    <div class="frame-4-bot">
                                            <div title="<?php echo strIdx( 149 );?>" class="float-left">
                                                    <i class="text-10 pad-7 fas fa-key"></i>
                                                    <label class="text-10">api key</label>
                                                    <p class="p-1"></p>
                                            </div>

                                            <div title="<?php echo strIdx( 149 );?>" class="float-left pad-1">    
                                                    <input class="input-10 color-settings color-input-back" id="SE_API_key" name="SE_API_key" type="password" value="<?php echo decodeString(139, $key_seed);?>">
                                                    <p class="p-1"></p>   
                                            </div>
                                            <div id="api_passwd" onclick="toggelPasswordVisibility('SE_API_key')" class="float-left pad-1 cursor-pointer">        
                                                    <span><i class="color-menu pad-7 fas fa-eye"></i></span>
                                            </div>
                                            <p></p>

                                            <div class="rTable">
                                                <div class="rTableRow" title="<?php echo strIdx( 150 );?>">
                                                    <div class="rTableCell width-290">
                                                        <i class="pad-7 text-10 fas fa-toggle-off"></i>
                                                        <label class="text-10"><?php echo strIdx( 160 );?></label>
                                                    </div>
                                                    <div class="rTableCell">
                                                        <input class="cursor-pointer" id="fs_rb_solaredge_active_on"  name="fs_rb_solaredge_active" type="radio" value="1" <?php if ( config_read( 141 ) == 1 ) { echo 'checked'; }?>><?php echo $sw_on ?>
                                                        <input class="cursor-pointer" id="fs_rb_solaredge_active_off" name="fs_rb_solaredge_active" type="radio" value="0" <?php if ( config_read( 141 ) == 0 ) { echo 'checked'; }?>><?php echo $sw_off ?>
                                                    </div>
                                                </div>
                                                <div class="rTableRow" title="<?php echo strIdx( 151 );?>">
                                                    <div class="rTableCell">
                                                        <i class="pad-7 text-10 fas fa-toggle-off"></i>
                                                        <label class="text-10"><?php echo strIdx( 161 );?></label>
                                                    </div>
                                                    <div class="rTableCell">
                                                        <input class="cursor-pointer" id="fs_rb_solaredge_smart_api_on"  name="fs_rb_smart_api" type="radio" value="1" <?php if ( config_read( 146 ) == 1 ) { echo 'checked'; }?>><?php echo $sw_on ?>
                                                        <input class="cursor-pointer" id="fs_rb_solaredge_smart_api_off" name="fs_rb_smart_api" type="radio" value="0" <?php if ( config_read( 146 ) == 0 ) { echo 'checked'; }?>><?php echo $sw_off ?>
                                                    </div>
                                                </div>
                                                <div class="rTableRow" title="<?php echo strIdx( 826 );?>">
                                                    <div class="rTableCell">
                                                        <i class="pad-7 text-10 fas fa-toggle-off"></i>
                                                        <label class="text-10"><?php echo strIdx( 825 );?></label>
                                                    </div>
                                                    <div class="rTableCell">
                                                        <input class="cursor-pointer" id="fs_rb_solaredge_lean_on"  name="fs_rb_solaredge_lean" type="radio" value="1" <?php if ( $lean_mode == 1 ) { echo 'checked'; }?>><?php echo $sw_on ?>
                                                        <input class="cursor-pointer" id="fs_rb_solaredge_lean_off" name="fs_rb_solaredge_lean" type="radio" value="0" <?php if ( $lean_mode == 0 ) { echo 'checked'; }?>><?php echo $sw_off ?>
                                                    </div>
                                                </div>
                                                <div class="rTableRow" title="<?php echo strIdx( 827 );?>">
                                                    <div class="rTableCell">
                                                        <i class="pad-7 text-10 far fa-clock"></i>
                                                        <label class="text-10"><?php echo strIdx( 823 );?></label>
                                                    </div>
                                                    <div class="rTableCell">
                                                        <select name="solaredge_poll_interval" id="solaredge_poll_interval" class="select-7 color-menu color-input-back cursor-pointer">
                                                            <?php selectorNumbers( array( 30, 45, 60, 90, 120, 180, 240, 360, 720 ), $poll_interval, strIdx( 824 ), '' ); ?>
                                                        </select>
                                                    </div>
                                                </div>
                                                <div class="rTableRow" title="<?php echo strIdx( 827 );?>">
                                                    <div class="rTableCell">
                                                        <i class="pad-7 text-10 fas fa-calculator"></i>
                                                        <label class="text-10"><?php echo strIdx( 828 );?></label>
                                                    </div>
                                                    <div id="solar_credit_month" class="rTableCell text-10"></div>
                                                </div>
                                                <div class="rTableRow" title="<?php echo strIdx( 152 );?>">
                                                    <div class="rTableCell">
                                                        <i class="pad-7 text-10 fas fa-toggle-off"></i>
                                                        <label class="text-10"><?php echo strIdx( 162 );?></label>
                                                    </div>
                                                    <div class="rTableCell">
                                                        <input class="cursor-pointer" id="fs_rb_solaredge_reload_on"  name="fs_rb_solaredge_reload" type="radio" value="1" ><?php echo $sw_on ?>
                                                        <input class="cursor-pointer" id="fs_rb_solaredge_reload_off" name="fs_rb_solaredge_reload" type="radio" value="0" checked ><?php echo $sw_off ?>
                                                    </div>
                                                </div>
                                                <div class="rTableRow" title="<?php echo strIdx( 820 );?>">
                                                    <div class="rTableCell">
                                                        <i class="pad-7 text-10 fas fa-calendar-alt"></i>
                                                        <label class="text-10"><?php echo strIdx( 817 );?></label>
                                                    </div>
                                                    <div class="rTableCell">
                                                        <select name="solaredge_reload_days" id="solaredge_reload_days" class="select-7 color-menu color-input-back cursor-pointer">
                                                            <?php selectorNumbers( array( 31, 90, 180, 365, 0 ), $reload_days, strIdx( 818 ), strIdx( 819 ) ); ?>
                                                        </select>
                                                        <span id="solar_credit_reload" class="text-10"></span>
                                                    </div>
                                                </div>
                                                <div class="rTableRow" title="<?php echo strIdx( 153 );?>">
                                                    <div class="rTableCell">
                                                        <i class="pad-7 text-10 fas fa-toggle-off"></i>
                                                        <label class="text-10"><?php echo strIdx( 163 );?></label>
                                                    </div>
                                                    <div class="rTableCell">
                                                        <input class="cursor-pointer" id="fs_rb_solaredge_reconfig_on"  name="fs_rb_solaredge_reconfig" type="radio" value="1" ><?php echo $sw_on ?>
                                                        <input class="cursor-pointer" id="fs_rb_solaredge_reconfig_off" name="fs_rb_solaredge_reconfig" type="radio" value="0" checked><?php echo $sw_off ?>
                                                    </div>
                                                </div>

                                                <div class="rTableRow" title="<?php echo strIdx( 224 );?>">
                                                    <div class="rTableCell">
                                                        <i class="pad-7 text-10 fas fa-toggle-off"></i>
                                                        <label class="text-10"><?php echo strIdx( 223 );?></label>
                                                    </div>
                                                    <div class="rTableCell">
                                                        <input class="cursor-pointer" id="fs_rb_solaredge_factory_on"  name="fs_rb_solaredge_factory" type="radio" value="1" ><?php echo $sw_on ?>
                                                        <input class="cursor-pointer" id="fs_rb_solaredge_factory_off" name="fs_rb_solaredge_factory" type="radio" value="0" checked><?php echo $sw_off ?>
                                                    </div>
                                                </div>
                                                
                                                <div class="rTableRow" title="<?php echo strIdx( 154 );?>">
                                                    <div class="rTableCell">
                                                    <span class="fa-layers fa-gw">
                                                        <i class="text-10 fas fa-euro-sign" data-fa-transform="shrink-2 left-5"></i>
                                                        <i class="text-10 fas fa-bolt"      data-fa-transform="shrink-2 right-5"></i>
                                                    </span>
                                                        <label class="text-10"><?php echo strIdx( 164 );?></label>
                                                    </div>
                                                    <div class="rTableCell">
                                                        <select name="tariff" id="tariff" class="select-7 color-menu color-input-back cursor-pointer">
                                                            <?php 
                                                            $mode = config_read( 143 );
                                                            selectorTariffMode( $mode );
                                                            ?>
                                                        </select>
                                                    </div>
                                                </div>

                                                <!-- onchange="selectorUpdate('#tariff','#i_tariff')" -->
                                            </div>
                                            <p></p>

                                            <div class='pad-12'>
                                                <div id="siteid-list-table"></div>
                                            </div>
                                            <p></p>

                                    </div>
                                    <p></p>
                                    <div class="frame-4-top">
                                            <span class="text-15"><?php echo strIdx( 159 );?></span>
                                    </div>
                                    <div class="frame-4-bot">
                                    <div class="rTable">
                                        <div class="rTableRow">
                                            <div class="rTableCell width-290">
                                                <i class="pad-7 text-10 far fa-clock"></i>
                                                <label class="text-10"><?php echo strIdx( 157 );?></label>
                                            </div>
                                            <div id="api_succes_timestamp" class="rTableCell text-10">
                                                ??-??-?? ??:??:??
                                            </div>
                                        </div>
                                    </div>
                                       
                                    <div class="rTable">
                                        <div class="rTableRow">
                                            <div class="rTableCell width-290">
                                                <i class="pad-7 text-10 far fa-clock"></i>
                                                <label class="text-10"><?php echo strIdx( 156 );?></label>
                                            </div>
                                            <div id="api_failed_timestamp" class="rTableCell text-10">
                                                ??-??-?? ??:??:??
                                            </div>
                                        </div>
                                    </div>
                                    <div class="rTable">
                                        <div class="rTableRow" title="<?php echo strIdx( 856 );?>">
                                            <div class="rTableCell width-290">
                                                <i class="pad-7 text-10 fas fa-coins"></i>
                                                <label class="text-10"><?php echo strIdx( 847 );?></label>
                                            </div>
                                            <div id="credit_remaining" class="rTableCell text-10"><?php echo strIdx( 854 );?></div>
                                        </div>
                                    </div>
                                    <div class="rTable">
                                        <div class="rTableRow" title="<?php echo strIdx( 856 );?>">
                                            <div class="rTableCell width-290">
                                                <i class="pad-7 text-10 fas fa-chart-line"></i>
                                                <label class="text-10"><?php echo strIdx( 848 );?></label>
                                            </div>
                                            <div id="credit_consumed" class="rTableCell text-10">-</div>
                                        </div>
                                    </div>
                                    <div class="rTable">
                                        <div class="rTableRow" title="<?php echo strIdx( 856 );?>">
                                            <div class="rTableCell width-290">
                                                <i class="pad-7 text-10 far fa-calendar-alt"></i>
                                                <label class="text-10"><?php echo strIdx( 849 );?></label>
                                            </div>
                                            <div id="credit_cycle" class="rTableCell text-10">-</div>
                                        </div>
                                    </div>
                                    <div class="rTable">
                                        <div class="rTableRow" title="<?php echo strIdx( 856 );?>">
                                            <div class="rTableCell width-290">
                                                <i class="pad-7 text-10 fas fa-hourglass-half"></i>
                                                <label class="text-10"><?php echo strIdx( 850 );?></label>
                                            </div>
                                            <div id="credit_forecast" class="rTableCell text-10">-</div>
                                        </div>
                                    </div>
                                    <p></p>   

                                    </div>
                                    <!-- placeholder variables for session termination -->
                                    <input type="hidden" name="logout" id="logout" value="">
                                    <input type="hidden" name="solar_edge_config" id="solar_edge_config" value="">
                                </form>
                            </div>
                            
                            <div id="right-wrapper-config-right">
                                    <div class="frame-4-top">
                                            <span class="text-15"><?php echo strIdx( 155 );?></span>
                                    </div>
                                    <div class="frame-4-bot text-10">
                                            <img alt="PI GPIO pin layout" src="./img/SolarEdge_logo_header_new_0.svg" align="left" width="170">
                                            <p><br></p>
                                            <?php echo strIdx( 148 );?>

                                    </div>
                                    
                            </div>
                    </div>        
                        <!-- end inner block right part of screen -->
        </div>        
        <?php echo div_err_succes();?>
        
        <?php 
        //echo "check ".$err_str.'<br>';
        if ($err_cnt > 0) {        
echo <<< "END"
<script>
        $(function () {
                $('#err_msg_text').html("$err_str");
        });
</script>
END;
        }
        # nu alleen bij de save van de api key
        #updateConfigDb("update config set parameter = '1' where ID = 144"); // trigger the Watchdog to do an P1SolarEdgeSetup.py --savesites, this reloads the sites for the API key
        ?>
<?php echo autoLogout(); ?>
</body>
</html>
