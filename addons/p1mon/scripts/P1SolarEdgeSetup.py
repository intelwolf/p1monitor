# run manual with ./P1SolarEdgeSetup

import argparse
import atexit
import const
import data_struct_lib
import datetime_delta_lib
import datetime
import json_lib
import inspect
import makeLocalTimeString
import logger
import os
import pwd
import power_tariff_lib
import solaredge_lib
import solaredge_shared_lib
import sqldb
import signal
import sys
import time

# programme name.
prgname = 'P1SolarEdgeSetup'

config_db                   = sqldb.configDB()
rt_status_db                = sqldb.rtStatusDb()
power_production_solar_db   = sqldb.powerProductionSolarDB()

def valid_date( text ):
    try:
        return datetime.datetime.strptime( text, "%Y-%m-%d" ).strftime( "%Y-%m-%d" )
    except ValueError:
        raise argparse.ArgumentTypeError( "'" + text + "' is geen geldige datum, gebruik YYYY-MM-DD" )

def Main( argv ): 

    my_pid = os.getpid()

    flog.info( "Start van programma met process id " + str(my_pid) )
    flog.info( inspect.stack()[0][3] + ": wordt uitgevoerd als user -> " + pwd.getpwuid( os.getuid() ).pw_name )

    parser = argparse.ArgumentParser(description='help informatie')
    parser = argparse.ArgumentParser(add_help=False) # suppress default UK help text

    parser.add_argument('-h', '--help', 
        action='help', default=argparse.SUPPRESS,
        help='Laat dit bericht zien en stop.')
    parser.add_argument( '-ss',  '--savesites', 
        required=False, action="store_true" ,
        help = "lees en bewaar alle site ID's van API key." )
    parser.add_argument( '-rs',  '--removesites', 
        required=False, 
        action="store_true",
        help = " wis alle site IDs van de API key" )
    parser.add_argument( '-ds',   '--datessites', 
        required=False, action="store_true",
        help="lees de start en eind datum in van alle 'sites, heeft een configuratie nodig (zie savesites)." )
    parser.add_argument( '-rl',  '--reloadsites',
        required=False, 
        action="store_true",
        help="lees alle SolarEdge kWh waarden in en overschrijf de database." )
    parser.add_argument( '-rd',  '--reloaddays',
        required=False, type=int, default=None, metavar='N',
        help="SolarEdge API V2: beperk het herladen van 15 minuten, uur en dag data tot de laatste N dagen (bespaart API credits).")
    parser.add_argument( '-fd',  '--fromdate',
        required=False, type=valid_date, default=None, metavar='YYYY-MM-DD',
        help="SolarEdge API V2: herlaad alleen de data vanaf deze datum (met --reloadsites). Zonder --todate tot vandaag.")
    parser.add_argument( '-td',  '--todate',
        required=False, type=valid_date, default=None, metavar='YYYY-MM-DD',
        help="SolarEdge API V2: herlaad alleen de data tot en met deze datum (met --reloadsites en --fromdate).")
    parser.add_argument( '-dr',  '--dryrun',
        required=False, action="store_true",
        help="SolarEdge API V2: toon alleen het aantal API calls (credits) dat --reloadsites nodig heeft, er wordt niets opgehaald.")
    parser.add_argument( '-oe',  '--oauthexchange',
        required=False, action="store_true",
        help="SolarEdge API V2: wissel de autorisatiecode uit de web pagina in voor tokens (OAuth) en schrijf het token bestand.")
    parser.add_argument( '-ddb',  '--deletedb',
        required=False,
        action="store_true",
        help="Wis alle energie data van de sites die als gewist zijn gemarkeerd." )
    parser.add_argument( '-g',  '--genesis',
        required=False,
        action="store_true",
        help="Wis alle data en configuratie (fabrieks instelling)." )

    args = parser.parse_args()
    if args.fromdate is not None or args.todate is not None:
        if args.reloadsites == False:
            parser.error( '--fromdate en --todate horen bij --reloadsites' )
        if args.reloaddays is not None:
            parser.error( '--reloaddays kan niet samen met --fromdate of --todate' )
        if args.fromdate is None:
            parser.error( '--todate heeft ook --fromdate nodig' )
        if args.todate is not None and args.todate < args.fromdate:
            parser.error( '--todate ligt voor --fromdate' )
    if args.reloaddays is not None and args.reloaddays < 1:
        parser.error( '--reloaddays moet minimaal 1 zijn.' )

    ###################################
    # init stuff                      #
    ###################################

    ####################################
    # open van config status database  #
    ####################################
    try:
        config_db.init(const.FILE_DB_CONFIG,const.DB_CONFIG_TAB)
    except Exception as e:
        flog.critical( inspect.stack()[0][3] + ": database niet te openen(1)." + const.FILE_DB_CONFIG + ") melding:" + str(e.args[0]) )
        sys.exit(1)
    flog.debug(inspect.stack()[0][3]+": database tabel "+const.DB_CONFIG_TAB+" succesvol geopend.")

    try:    
        rt_status_db.init(const.FILE_DB_STATUS,const.DB_STATUS_TAB)
    except Exception as e:
        flog.critical(inspect.stack()[0][3]+": Database niet te openen(2)."+const.FILE_DB_STATUS+") melding:"+str(e.args[0]))
        sys.exit(1)
    flog.info(inspect.stack()[0][3]+": database tabel "+const.DB_STATUS_TAB+" succesvol geopend.")

    ########################################################
    # reset all the setting to factory settings and delete #
    # all the data                                         #
    ########################################################
    if args.genesis == True:

        try: # clear the configuration
            config_db.strset( "" , 140, flog )
            flog.info( inspect.stack()[0][3] + ": configuratie van sites gewist." )
        except Exception as e:
            flog.critical( inspect.stack()[0][3] + ": configuratie van sites kan niet worden gewist -> " + str(e.args[0]) )
        
        try: # reset all the option to factory set
            config_db.strset( ""  , 139, flog ) # API key delete.
            config_db.strset( "0" , 141, flog ) # processing is not active.
            config_db.strset( "0" , 142, flog ) # reload data off.
            config_db.strset( "1" , 143, flog ) # tariff mode.
            config_db.strset( "0" , 144, flog ) # don't get site info.
            config_db.strset( "0" , 145, flog ) # solar reset info.
            config_db.strset( "1" , 146, flog ) # smart update mode.
            flog.info( inspect.stack()[0][3] + ": fabrieks instellingen herstelt." )
        except Exception as e:
            flog.critical( inspect.stack()[0][3] + ": configuratie van sites kan niet worden gewist -> " + str(e.args[0]) )

        try: # SolarEdge API V2: the OAuth login, the reload period and the reader settings go back to the defaults.
            for config_id, value in ( ( 901, "" ), ( 902, "" ), ( 903, "" ), ( 904, "" ), ( 905, "0" ), ( 906, "" ), ( 907, "90" ), ( 908, "60" ), ( 909, "1" ), ( 910, "" ) ):
                config_db.strset( value, config_id, flog )
            if os.path.isfile( solaredge_lib.OAUTH_FILE ):
                os.remove( solaredge_lib.OAUTH_FILE ) # the token file is a credential too, like the API key.
            flog.info( inspect.stack()[0][3] + ": OAuth gegevens, token bestand en API v2 instellingen hersteld." )
        except Exception as e:
            flog.warning( inspect.stack()[0][3] + ": OAuth gegevens konden niet worden gewist -> " + str( e ) )

        # open van power production database for the solar data
        try:
            power_production_solar_db.init( const.FILE_DB_POWERPRODUCTION , const.DB_POWERPRODUCTION_SOLAR_TAB, flog )
        except Exception as e:
            flog.critical( inspect.stack()[0][3] + ": Database niet te openen." + const.FILE_DB_POWERPRODUCTION + " melding:" + str(e.args[0]) )
            sys.exit(1)
        flog.info( inspect.stack()[0][3] + ": database tabel " + const.DB_POWERPRODUCTION_SOLAR_TAB + " succesvol geopend." )

        solaredge_shared_lib.delete_all_record(db=power_production_solar_db, table=const.DB_POWERPRODUCTION_SOLAR_TAB, flog=flog )

        flog.info( inspect.stack()[0][3] + ": Wissen van database en configuratie afgerond." ) 

        sys.exit( 0 )


    #######################################################
    # delete the records from the sqlite database when    #
    # marked voor deleting                                #
    #######################################################
    if args.deletedb == True:
     
        # get rid of inactive sites and such.
        solaredge_shared_lib.clean_config_db( config_db=config_db, flog=flog ) 

        list_of_sites = solaredge_shared_lib.load_list_of_sites_from_config_db( db=config_db, flog=flog )

        # open van power production database for the solar data
        try:
            power_production_solar_db.init( const.FILE_DB_POWERPRODUCTION , const.DB_POWERPRODUCTION_SOLAR_TAB, flog )
        except Exception as e:
            flog.critical( inspect.stack()[0][3] + ": Database niet te openen." + const.FILE_DB_POWERPRODUCTION + " melding:" + str(e.args[0]) )
            sys.exit(1)
        flog.info( inspect.stack()[0][3] + ": database tabel " + const.DB_POWERPRODUCTION_SOLAR_TAB + " succesvol geopend." )

        for item in list_of_sites:
            try:
                if item['DB_DELETE']: 
                    timeperiod_id = int( item['DB_INDEX'] )
                    sql_del = "delete from " + const.DB_POWERPRODUCTION_SOLAR_TAB +\
                         " where power_source_id=1 and TIMEPERIOD_ID between " + str( timeperiod_id) + " and " + str( timeperiod_id + 5)
                    power_production_solar_db.excute( sql_del )
                    flog.info( inspect.stack()[0][3] + ": Database delete uitgevoerd voor site id " + str( item['ID'] ) + " en DB index " + str(item['DB_INDEX']) )
            except Exception as e:
                flog.error( inspect.stack()[0][3] + ": Database delete gefaald voor site id " + str( item['ID'] ) )
        

        solaredge_shared_lib.database_clean_up( db=power_production_solar_db, flog=flog, db_config=config_db )

        flog.info( inspect.stack()[0][3] + ": Wissen van energie data van de sites die als gewist zijn gemarkeerd gereed." ) 

        sys.exit( 0 )

    ###################################################################
    # SolarEdge API V2 OAuth: swap the one time code that the web     #
    # page stored in the config database for tokens and write the     #
    # token file. Config items: 901 client id, 902 client secret      #
    # (encrypted), 903 redirect URI, 904 code|site id, 906 result.    #
    # Combined with --savesites the site is saved right after.        #
    ###################################################################
    if args.oauthexchange == True:
        flog.info( inspect.stack()[0][3] + ": optie oauthexchange gestart" )
        exchange_ok = False
        try:
            client_id     = config_db.strget( 901, flog )[1].strip()
            client_secret = solaredge_shared_lib.read_encrypted( config_db, 902, 'solaredgeoauth', flog )
            redirect_uri  = config_db.strget( 903, flog )[1].strip()
            code, _separator, site_id = config_db.strget( 904, flog )[1].strip().partition( '|' )
            if len( client_id ) == 0 or len( client_secret ) == 0 or len( redirect_uri ) == 0 or len( code ) == 0:
                raise ValueError( "client id, client secret, redirect URI en autorisatiecode zijn alle vier nodig" )
            oauth = solaredge_lib.exchange_authorization_code( client_id, client_secret, code, redirect_uri, site_id=site_id )
            result = "OK|site " + str( oauth.get( 'site_id' ) )
            config_db.strset( "", 902, flog )   # the secret is in the token file now.
            exchange_ok = True
            flog.info( inspect.stack()[0][3] + ": OAuth koppeling gelukt, token bestand geschreven." )
        except Exception as e:
            result = "ERROR|" + str( e.args[0] if len( e.args ) > 0 else e )[0:150]
            flog.error( inspect.stack()[0][3] + ": OAuth koppeling gefaald. melding: " + result )
        config_db.strset( "", 904, flog )       # the code can be used only once.
        config_db.strset( datetime.datetime.now().strftime( "%Y-%m-%d %H:%M:%S" ) + "|" + result, 906, flog )
        rt_status_db.timestamp( 111 if exchange_ok else 112, flog )
        if exchange_ok == False:
            sys.exit( 1 )
        if args.savesites == False:
            sys.exit( 0 )

    #########################################
    # get solaredge API key from config DB  #
    #########################################
    # SolarEdge Monitoring API V2 credentials: the OAuth token file (homeowner, Site
    # Access) takes precedence over the Fleet Access API key in the config database.
    solaredge_apikey = ""
    try:
        solaredge_apikey = solaredge_shared_lib.read_api_key( config_db )
    except Exception as e:
        if not solaredge_lib.oauth_configured():
            rt_status_db.timestamp( 112, flog )
            flog.critical( inspect.stack()[0][3] + ": API key fout. melding: " + str(e.args[0]) )
            sys.exit(1)

    try:
        solar_edge = solaredge_lib.Solaredge( solaredge_apikey, debug=False ) # debug is for the solaredge lib only.
        rt_status_db.timestamp( 111, flog )
    except Exception as e:
        rt_status_db.timestamp( 112, flog )
        flog.critical( inspect.stack()[0][3] + ": API credentials fout. melding: " + str(e.args[0]) )
        sys.exit(1)

    # store the credit balance for the web page when this program ends, after a reload or a new OAuth login.
    atexit.register( solaredge_shared_lib.save_credits, solar_edge, config_db, flog )

    #######################################################
    # try to reload all the data from sites from the      #
    # config set. do this for multipele sites             #
    #######################################################
    if args.reloadsites == True:
        
        flog.info( inspect.stack()[0][3]+" optie reload sites gestart" )

        # get rid of inactive sites and such.
        solaredge_shared_lib.clean_config_db( config_db=config_db, flog=flog ) 

        """"
        print ( "weekend 2021-04-18 09:00:00=",power_tariff_lib.get_hour_percentages('2021-04-18 09:00:00', tariff_set=1 ) )
        print ( "week 2021-04-19 09:00:00="   ,power_tariff_lib.get_hour_percentages('2021-04-19 09:00:00', tariff_set=1 ) )
        print ( "week 2021-04-19 07:00:00="   ,power_tariff_lib.get_hour_percentages('2021-04-19 07:00:00', tariff_set=1 ) )
        print ( "week 2021-04-19 06:00:00="   ,power_tariff_lib.get_hour_percentages('2021-04-19 06:00:00', tariff_set=1 ) )
        print ( "week 2021-04-19 06:00:00="   ,power_tariff_lib.get_hour_percentages('2021-04-19 06:00:00', tariff_set=1 ) )
        print ( "week 2021-04-19 21:00:00="   ,power_tariff_lib.get_hour_percentages('2021-04-19 21:00:00', tariff_set=1 ) )
        print ( "week 2021-04-19 21:00:00="   ,power_tariff_lib.get_hour_percentages('2021-04-19 21:00:00', tariff_set=2 ) )
        print ( "week 2021-04-19 23:00:00="   ,power_tariff_lib.get_hour_percentages('2021-04-19 23:00:00', tariff_set=2 ) )
        sys.exit()
        """
        # open van power production database for the solar data
        try:
            power_production_solar_db.init( const.FILE_DB_POWERPRODUCTION , const.DB_POWERPRODUCTION_SOLAR_TAB, flog )
        except Exception as e:
            flog.critical( inspect.stack()[0][3] + ": Database niet te openen." + const.FILE_DB_POWERPRODUCTION + " melding:" + str(e.args[0]) )
            sys.exit(1)
        flog.info( inspect.stack()[0][3] + ": database tabel " + const.DB_POWERPRODUCTION_SOLAR_TAB + " succesvol geopend." )

        tariff_index = int(1)
        try:
            id, tariff_type, _label = config_db.strget( 143, flog ) 
            tariff_index = int(tariff_type)
            flog.debug(inspect.stack()[0][3]+": hoog/laag berekend tarief is " + str( tariff_index ) )
        except Exception as e:
            flog.warning( inspect.stack()[0][3] + ":  hoog/laag berekend tarief kon niet worden gelezen, tarief hoog wordt gebruikt -> " + str(e.args[0]) ) 

        # refresh the dates
        list_of_sites = solaredge_shared_lib.load_list_of_sites_from_config_db( db=config_db, flog=flog )
        list_of_sites = solaredge_shared_lib.arg_dates_function( solar_edge, flog=flog, list_of_sites=list_of_sites, status_db=rt_status_db )
        solaredge_shared_lib.save_list_of_sites_to_config_db( config_db, list_of_sites, flog ) 

        end_date   = makeLocalTimeString.makeLocalTimeString( mode='short' ) # use current time for the end date in the API call.
        start_date = makeLocalTimeString.makeLocalTimeString( mode='short' )

        # cleaned set of valid site id's to use in the API call, set used to make sure id's are unique.
        api_query_set_of_ids = set()

        for item in list_of_sites:
            try:
               
                try:
                    # check if active else skip
                    if item['SITE_ACTIVE'] == False:
                        flog.info( inspect.stack()[0][3] + ": site ID " + str( item['ID'] ) + " wordt niet verwerkt, site is niet actief." )
                        continue

                    if len(item['START_DATE']) != 10: #not a valid date length, probably not set. So skip. 
                         flog.info( inspect.stack()[0][3] + ": site ID " + str( item['ID'] ) + " wordt verwerkt niet , datum niet correct." )
                         continue

                    # determine start date  (smalest date) and list of ID's to feth from API.
                    # end date will allways be the current date 
                    if item['START_DATE'] < start_date: 
                        start_date = item['START_DATE']

                    api_query_set_of_ids.add( item['ID'] )
                    
                except Exception as e:
                    flog.warning( inspect.stack()[0][3] + ": probleem met herladen van site ID " + str( item['ID'] ) + " -> " + str(e.args[0]) )
            except Exception as e:
                flog.error( inspect.stack()[0][3] + ": herladen van sites mislukt gestopt -> " + str(e.args[0]) )
                sys.exit( 1 )

        # make list from a set to sort
        api_query_list_of_ids = list( api_query_set_of_ids )
        api_query_list_of_ids.sort()

        # check if we any site(s) id's else stop.
        if len(api_query_set_of_ids) == 0:
            flog.warning( inspect.stack()[0][3] + ": gestopt er zijn geen site(s) geconfigureerd." ) 
            sys.exit(1)

        #print( "api_query_set_of_ids" ,api_query_set_of_ids )
        

        ############################################################
        # start API calls                                          #
        ############################################################

        ############################################################
        # request to the API are done for al site id's in the list #
        # when dates exceed the maximum date range then multiple   #
        # API calls must be made.                                  #
        # the largest time frame for the sites is used to make     #
        # sure al data is recieved                                 #
        # the SolarEdge API has the following max date ranges      #
        # QUARTER_OF_AN_HOUR or HOUR is one month.                 #
        # DAY MONTH, YEAR is one year.                             #
        # P1 Monitor retention is:                                 #
        # - MIN (QUARTER_OF_AN_HOUR) 31 days                       #
        # - HOUR, DAY 1096 DAYS(3 year )                           #
        # - MONTH, YEAR UNLIMTED                                   #
        ############################################################


        ############################################################
        # SolarEdge API V2: every call costs one credit and the    #
        # time window per call is small (15 min = 12 hours, hour = #
        # 24 hours). P1 Monitor deletes 15 minute data older than  #
        # 31 days and hour data older than 1096 days anyway, so    #
        # never ask for that. --reloaddays N limits it further.    #
        # Day, month and year data are cheap and always complete,  #
        # unless --reloaddays is used for the day data.            #
        ############################################################
        today_date = end_date # retention (31 days, 1096 days) is always counted from today, also for a period in the past.
        site_start = start_date

        def limit_start( days ):
            if days is None:
                return start_date
            limit = ( datetime.datetime.strptime( end_date, "%Y-%m-%d" ) - datetime.timedelta( days=days ) ).strftime('%Y-%m-%d')
            return max( start_date, limit )

        def days_before_today( days ):
            return ( datetime.datetime.strptime( today_date, "%Y-%m-%d" ) - datetime.timedelta( days=days ) ).strftime('%Y-%m-%d')

        def last_day_of_month( date_text ):
            first = datetime.datetime.strptime( date_text[0:7] + "-01", "%Y-%m-%d" )
            return ( ( first + datetime.timedelta( days=32 ) ).replace( day=1 ) - datetime.timedelta( days=1 ) ).strftime('%Y-%m-%d')

        ############################################################
        # --fromdate [--todate]: only a period is reloaded.        #
        # Day data follows the period. 15 minute and hour data are #
        # only read for the part that P1 Monitor keeps. Month and  #
        # year data are read for the whole months and years, SolarEdge #
        # returns the total of the calendar month or year.         #
        ############################################################
        period_reload = False
        if args.fromdate is not None:
            period_reload = True
            period_from   = args.fromdate
            period_to     = args.todate if args.todate is not None else today_date
            if period_from < site_start:
                flog.warning( inspect.stack()[0][3] + ": --fromdate " + period_from + " ligt voor de start van de site, " + site_start + " wordt gebruikt." )
                period_from = site_start
            if period_to > today_date:
                flog.warning( inspect.stack()[0][3] + ": --todate " + period_to + " ligt in de toekomst, " + today_date + " wordt gebruikt." )
                period_to = today_date
            if period_from > period_to:
                flog.error( inspect.stack()[0][3] + ": de periode " + args.fromdate + " tot " + period_to + " bevat geen dagen na de start van de site (" + site_start + ")." )
                sys.exit( 1 )
            start_date, end_date = period_from, period_to
            day_start,    day_end    = start_date, end_date
            hour_start,   hour_end   = max( start_date, days_before_today( 1096 ) ), end_date
            minute_start, minute_end = max( start_date, days_before_today( 31 ) ),   end_date
            month_start,  month_end  = start_date[0:7] + "-01", min( last_day_of_month( end_date ), today_date )
            year_start,   year_end   = start_date[0:4] + "-01-01", min( end_date[0:4] + "-12-31", today_date )
        else:
            day_start    = limit_start( args.reloaddays )
            hour_start   = limit_start( min( args.reloaddays, 1096 ) if args.reloaddays else 1096 )
            minute_start = limit_start( min( args.reloaddays, 31   ) if args.reloaddays else 31   )
            day_end = hour_end = minute_end = month_end = year_end = end_date
            month_start = year_start = start_date

        run_hour   = hour_start   <= hour_end
        run_minute = minute_start <= minute_end
        if period_reload == True:
            if run_hour == False:
                flog.info( inspect.stack()[0][3] + ": de periode ligt buiten de bewaartermijn van 1096 dagen, uurdata wordt overgeslagen." )
            if run_minute == False:
                flog.info( inspect.stack()[0][3] + ": de periode ligt buiten de bewaartermijn van 31 dagen, kwartierdata wordt overgeslagen." )

        # The reload calculates the running totals from 0 for every date window that it writes: for every month of
        # hour data and every year of day data, and from the start of a part when only a part is reloaded.
        # That makes the totals jump back to 0 in the middle of the history. After the reload the totals are
        # therefore recalculated over the whole series, see rechain_totals() at the end.
        def rechain_totals( timeperiod_id, first_date ):
            """Recalculate the running totals of one period of one site from first_date to the last record,
            starting at the totals of the last record before first_date. Only the totals are updated."""
            table  = const.DB_POWERPRODUCTION_SOLAR_TAB
            first_timestamp = first_date + " 00:00:00"
            where  = " where power_source_id=1 and TIMEPERIOD_ID=" + str( timeperiod_id )
            offset_high = offset_low = 0.0
            previous = power_production_solar_db.select_rec( "select PRODUCTION_KWH_HIGH_TOTAL, PRODUCTION_KWH_LOW_TOTAL from " + table + where +
                " and timestamp = ( select max(timestamp) from " + table + where + " and timestamp < '" + first_timestamp + "' )" )
            if len( previous ) > 0:
                offset_high, offset_low = float( previous[0][0] ), float( previous[0][1] )
            rows = power_production_solar_db.select_rec( "select TIMESTAMP, PRODUCTION_KWH_HIGH, PRODUCTION_KWH_LOW from " + table + where +
                " and timestamp >= '" + first_timestamp + "' order by timestamp" )
            records = [ [ r[0], timeperiod_id, 1, float( r[1] ), float( r[2] ), 0.0, 0.0, 0.0 ] for r in rows ]
            if len( records ) == 0:
                return 0
            solaredge_shared_lib.recalculate_totals( records, total_high_offset=offset_high, total_low_offset=offset_low, flog=flog )
            script = "begin;"
            for r in records:
                script += "update " + table + " set PRODUCTION_KWH_HIGH_TOTAL=" + str( r[5] ) + ", PRODUCTION_KWH_LOW_TOTAL=" + str( r[6] ) + \
                          ", PRODUCTION_KWH_TOTAL=" + str( r[7] ) + " where TIMESTAMP='" + r[0] + "' and TIMEPERIOD_ID=" + str( timeperiod_id ) + " and POWER_SOURCE_ID=1;"
            script += "commit;"
            power_production_solar_db.executescript( script )
            return len( records )

        def count_calls( first_date, last_date, unit, period=None ):
            if first_date > last_date:
                return 0
            if period is None:
                return solaredge_lib.count_requests( first_date, last_date, unit )
            return sum( solaredge_lib.count_requests( a, b, unit ) for a, b in
                datetime_delta_lib.create_date_list( first_date, last_date, period=period, range=1, repeatdate=True ) )

        calls_per_site = {
            'jaar'          : count_calls( year_start,   year_end,   solaredge_lib.API_YEAR ),
            'maand'         : count_calls( month_start,  month_end,  solaredge_lib.API_MONTH ),
            'dag'           : count_calls( day_start,    day_end,    solaredge_lib.API_DAY,    'y' ),
            'uur'           : count_calls( hour_start,   hour_end,   solaredge_lib.API_HOUR,   'm' ),
            '15 minuten'    : count_calls( minute_start, minute_end, solaredge_lib.API_MINUTE, 'm' ),
        }
        total_calls = ( sum( calls_per_site.values() ) + 1 ) * len( api_query_list_of_ids ) # +1 site details call.
        estimate_text = "geschatte API calls (credits) voor herladen van " + start_date + " tot " + end_date + ": " + str( total_calls ) + " voor " + \
            str( len( api_query_list_of_ids ) ) + " site(s), per site " + str( calls_per_site ) + \
            ", duur ongeveer " + str( round( total_calls * solaredge_lib.MIN_SECONDS_BETWEEN_CALLS / 60 ) ) + " minuten."
        flog.info( inspect.stack()[0][3] + ": " + estimate_text )
        if args.dryrun == True:
            sys.exit( 0 )

        flog.info( inspect.stack()[0][3] + ": herladen van site ID's " + str( api_query_list_of_ids ) +\
        " gestart voor periode van " + start_date + " tot " + end_date )

        #power_production_solar_db.excute('delete from powerproduction_solar') #TODO DEBUG

        ##########################################################################
        # YEAR processing, no date changes                                       #
        # there is no maximum period limit in the year range.                    #
        ##########################################################################
        tic = time.perf_counter()
        list_of_records = list()
        # start_date = "2016-10-25" #DEBUG om range fouten te testen
        try:
            
            data = solar_edge.get_energy( 
                api_query_list_of_ids,
                year_start, 
                year_end, 
                time_unit=solaredge_lib.API_YEAR  # DIFF
                )
            rt_status_db.timestamp( 111, flog )
            
            for idx in range( data['sitesEnergy']['count'] ):

                #print ( "siteId[x] = ",  data['sitesEnergy']['siteEnergyList'][idx]['siteId'])
                list_of_records.clear() 

                try:
                    site_id = data['sitesEnergy']['siteEnergyList'][idx]['siteId']
                    flog.info( inspect.stack()[0][3] + ": gestart met jaar data voor site ID " + str( site_id  ) )
                    db_sql_index_number = solaredge_shared_lib.read_db_index_from_list( site_id, list_of_sites )
                    data_set = data['sitesEnergy']['siteEnergyList'][idx ]['energyValues']['values']
                    #print ( "data_set = ", data_set )

                    for i in range( len(data_set) ):

                        kWh_value = data_set[i]['value']

                        if kWh_value == None:
                            continue # there is no valid data for this timestamp.
                    
                        rec = solaredge_shared_lib.POWER_PRODUCTION_SOLAR_INDEX_REC

                        rec[0] = data_set[i]['date'][:4]+"-01-01 00:00:00" # TIMESTAMP
                            
                        #flog.info( str(rec) )

                        rec[1] = db_sql_index_number + 5                              # TIMEPERIOD_ID
                        rec[2] = 1                                                    # POWER_SOURCE_ID set to Solar Edge ID, default to 0.

                        #tariff_index = 1
                        if tariff_index == 0:
                            rec[3] = round(  (kWh_value  / 1000 ), 3 ) # PRODUCTION_KWH_HIGH
                            rec[4] = 0                                 # PRODUCTION_KWH_LOW
                        else:
                            # get the low and high tariff pct's
                            high_tariff_pct, low_tariff_pct = power_tariff_lib.get_year_percentages( rec[0] )

                            # multiply by percentage and convert Wh to kWh.
                            rec[3] = round( ( (kWh_value * high_tariff_pct) / 1000 ), 3 ) # PRODUCTION_KWH_HIGH
                            rec[4] = round( ( (kWh_value * low_tariff_pct ) / 1000 ), 3 ) # PRODUCTION_KWH_LOW

                        flog.debug( inspect.stack()[0][3] + " record added = : " + str( rec ) )

                        list_of_records.append ( rec.copy() )

                except Exception as e:
                    flog.warning( inspect.stack()[0][3] + ": probleem met herladen data voor jaar informatie " + str( item['ID'] ) + " -> " + str(e.args[0]) )

                # set the totals of high, low en both
                solaredge_shared_lib.recalculate_totals( list_of_records )

                # make a string of SQL statements
                sql_script = solaredge_shared_lib.generate_sql_text ( list_of_records, flog )

                # power_production_solar_db.excute('delete from powerproduction_solar')
                #####################

                # Bulk processing is about 40% faster then record for record
                try:
                    power_production_solar_db.executescript( sql_script )
                except Exception as e:
                    flog.warning( inspect.stack()[0][3] + ": bulk update jaar gefaald, record voor record worden verwerkt." + str(e.args[0]) )
                    idx = 0

                    while idx < len( list_of_records ):
                        sql_script = solaredge_shared_lib.generate_sql_text ( list_of_records, flog , first_idx=idx, last_idx=idx )
                        power_production_solar_db.executescript( sql_script )
                        idx += 1

            toc = time.perf_counter()
            flog.info( inspect.stack()[0][3] + ": " + str( len(list_of_records) ) + " jaar records verwerkt in " + f"{toc - tic:0.3f} seconden." )

        except Exception as e:
            flog.warning( inspect.stack()[0][3] + ": probleem met herladen data voor jaar informatie " + str( item['ID'] ) + " -> " + str(e.args[0]) )


        ##########################################################################
        # MONTH processing, no date changes                                      #
        # there is no maximum period limit in the MONTH range.                   #
        ##########################################################################
        tic = time.perf_counter()
        list_of_records = list()
        # start_date = "2016-10-25" #DEBUG om range fouten te testen
        try:
            
            data = solar_edge.get_energy( 
                api_query_list_of_ids,
                month_start, 
                month_end, 
                time_unit=solaredge_lib.API_MONTH  #DIFF
                )
            rt_status_db.timestamp( 111, flog )
            
            for idx in range( data['sitesEnergy']['count'] ):

                #print ( "siteId[x] = ",  data['sitesEnergy']['siteEnergyList'][idx]['siteId'])
                list_of_records.clear()

                try:
                    site_id = data['sitesEnergy']['siteEnergyList'][idx]['siteId']
                    flog.info( inspect.stack()[0][3] + ": gestart met maand data voor site ID " + str( site_id  ) )
                    db_sql_index_number = solaredge_shared_lib.read_db_index_from_list( site_id, list_of_sites )
                    data_set = data['sitesEnergy']['siteEnergyList'][idx ]['energyValues']['values']
                    #print ( "data_set = ", data_set )

                    for i in range( len(data_set) ):

                        kWh_value = data_set[i]['value']

                        if kWh_value == None:
                            continue # there is no valid data for this timestamp.
                    
                        rec = solaredge_shared_lib.POWER_PRODUCTION_SOLAR_INDEX_REC

                        rec[0] = data_set[i]['date'][:7]+"-01 00:00:00" # TIMESTAMP
                            
                        #flog.info( str(rec) )

                        rec[1] = db_sql_index_number + 4                              # TIMEPERIOD_ID
                        rec[2] = 1                                                    # POWER_SOURCE_ID set to Solar Edge ID, default to 0.

                        #tariff_index = 2
                        if tariff_index == 0:
                            rec[3] = round(  (kWh_value  / 1000 ), 3 ) # PRODUCTION_KWH_HIGH
                            rec[4] = 0                                 # PRODUCTION_KWH_LOW
                        else:
                            # get the low and high tariff pct's
                            high_tariff_pct, low_tariff_pct = power_tariff_lib.get_month_percentages( rec[0] )

                            # multiply by percentage and convert Wh to kWh.
                            rec[3] = round( ( (kWh_value * high_tariff_pct) / 1000 ), 3 ) # PRODUCTION_KWH_HIGH
                            rec[4] = round( ( (kWh_value * low_tariff_pct ) / 1000 ), 3 ) # PRODUCTION_KWH_LOW

                        flog.debug( inspect.stack()[0][3] + " record added = : " + str( rec ) )

                        list_of_records.append ( rec.copy() )

                except Exception as e:
                    rt_status_db.timestamp( 112, flog )
                    flog.warning( inspect.stack()[0][3] + ": probleem met herladen data voor maand informatie " + str( item['ID'] ) + " -> " + str(e.args[0]) )

                # set the totals of high, low en both
                solaredge_shared_lib.recalculate_totals( list_of_records )

                # make a string of SQL statements
                sql_script = solaredge_shared_lib.generate_sql_text ( list_of_records, flog )

                # power_production_solar_db.excute('delete from powerproduction_solar')
                #####################

                # Bulk processing is about 40% faster then record for record
                try:
                    power_production_solar_db.executescript( sql_script )
                except Exception as e:
                    flog.warning( inspect.stack()[0][3] + ": bulk update maand gefaald, record voor record worden verwerkt." + str(e.args[0]) )
                
                    idx = 0
                    while idx < len( list_of_records ):
                        sql_script = solaredge_shared_lib.generate_sql_text ( list_of_records, flog , first_idx=idx, last_idx=idx )
                        power_production_solar_db.executescript( sql_script )
                        idx += 1

            toc = time.perf_counter()
            flog.info( inspect.stack()[0][3] + ": " + str( len(list_of_records) ) + " maand records verwerkt in " + f"{toc - tic:0.3f} seconden." )
        except Exception as e:
            flog.warning( inspect.stack()[0][3] + ": probleem met herladen data voor maand informatie " + str( item['ID'] ) + " -> " + str(e.args[0]) )

        #sys.exit()

        ##########################################################################
        # DAY processing, date changes needed                                    #
        # there is a maximum period limit in the day for one YEAR                #
        ##########################################################################

        tic = time.perf_counter()
        list_of_records = list()
        max_timestamp = '1970-01-01 00:00:00' # used to check that er no double records in the list 
        # limit range to dates that exceed the rentention period.
        # delete_limited_date = ( datetime.strptime(end_date,"%Y-%m-%d") - datetime.timedelta(days=1096) ).strftime('%Y-%m-%d')
        try:
            date_list = datetime_delta_lib.create_date_list( day_start, day_end, period = 'y', range=1, repeatdate=True )

            for date_set in date_list:
                #print("####################", date_set[0], date_set[1] )
                #continue

                # start_date = "2016-10-25" #DEBUG om range fouten te testen
            
                data = solar_edge.get_energy( 
                    api_query_list_of_ids,
                    date_set[0], 
                    date_set[1], 
                    time_unit=solaredge_lib.API_DAY  #DIFF
                    )
                rt_status_db.timestamp( 111, flog )

                for idx in range( data['sitesEnergy']['count'] ):
 
                    #print ( "siteId[x] = ",  data['sitesEnergy']['siteEnergyList'][idx]['siteId'])
                    list_of_records.clear()

                    try:
                        site_id = data['sitesEnergy']['siteEnergyList'][idx]['siteId']
                        flog.info( inspect.stack()[0][3] + ": gestart met dag data voor site ID " + str( site_id ) + " voor periode " +  str(date_set[0]) + " - "  + str(date_set[1]))
                        db_sql_index_number = solaredge_shared_lib.read_db_index_from_list( site_id, list_of_sites )
                        data_set = data['sitesEnergy']['siteEnergyList'][idx ]['energyValues']['values']
                        #print ( "data_set = ", data_set )

                        for i in range( len(data_set) ):

                            kWh_value = data_set[i]['value']

                            if kWh_value == None:
                                continue # there is no valid data for this timestamp.
                        
                            rec = solaredge_shared_lib.POWER_PRODUCTION_SOLAR_INDEX_REC

                            #rec[0] = data_set[i]['date']                                  # TIMESTAMP
                            
                            rec[0] = data_set[i]['date'][:10]+" 00:00:00" # TIMESTAMP
                            
                            #flog.info( str(rec) )

                            if rec[0] <= max_timestamp:                                   # Make sure there is no double value in the list
                                flog.debug( inspect.stack()[0][3] + " skipped timestamp  " + str( rec[0] ) + " all ready processed.")
                                continue
                            max_timestamp = rec[0] 

                            rec[1] = db_sql_index_number + 3                              # TIMEPERIOD_ID
                            rec[2] = 1                                                    # POWER_SOURCE_ID set to Solar Edge ID, default to 0.

                            #tariff_index = 1
                            if tariff_index == 0:
                                rec[3] = round(  (kWh_value  / 1000 ), 3 ) # PRODUCTION_KWH_HIGH
                                rec[4] = 0                                 # PRODUCTION_KWH_LOW
                            else:
                                # get the low and high tariff pct's
                                high_tariff_pct, low_tariff_pct = power_tariff_lib.get_day_percentages( rec[0] )

                                # multiply by percentage and convert Wh to kWh.
                                rec[3] = round( ( (kWh_value * high_tariff_pct) / 1000 ), 3 ) # PRODUCTION_KWH_HIGH
                                rec[4] = round( ( (kWh_value * low_tariff_pct ) / 1000 ), 3 ) # PRODUCTION_KWH_LOW

                            flog.debug( inspect.stack()[0][3] + " record added = : " + str( rec ) )

                            list_of_records.append ( rec.copy() )

                    except Exception as e:
                        rt_status_db.timestamp( 112, flog )
                        flog.warning( inspect.stack()[0][3] + ": probleem met herladen data voor dag informatie " + str( item['ID'] ) + " -> " + str(e.args[0]) )

                    # set the totals of high, low and both
                    solaredge_shared_lib.recalculate_totals( list_of_records )

                    # delete records from list that are to old
                    delete_limited_date = ( datetime.datetime.strptime(today_date,"%Y-%m-%d") - datetime.timedelta(days=1096) ).strftime('%Y-%m-%d')

                    clean_list = list()
                    for rec in list_of_records:
                        if rec[0][0:10] < delete_limited_date:
                            continue
                        else:
                            clean_list.append ( rec )

                    list_of_records.clear() # give memory back

                    # make a string of SQL statements
                    sql_script = solaredge_shared_lib.generate_sql_text ( clean_list, flog )

                    # power_production_solar_db.excute('delete from powerproduction_solar')
                    #####################

                    #Bulk processing is about 40% faster then record for record.
                    try:
                        power_production_solar_db.executescript( sql_script )
                    
                    except Exception as e:
                        flog.warning( inspect.stack()[0][3] + ": bulk update maand gefaald, record voor record worden verwerkt." + str(e.args[0]) )

                        idx = 0 # do fail save
                        while idx < len( clean_list ):
                            sql_script = solaredge_shared_lib.generate_sql_text ( clean_list, flog , first_idx=idx, last_idx=idx )
                            power_production_solar_db.executescript( sql_script )
                            idx += 1

            toc = time.perf_counter()
            flog.info( inspect.stack()[0][3] + ": " + str( len(clean_list) ) + " dag records verwerkt in " + f"{toc - tic:0.3f} seconden." )

        except Exception as e:
            flog.warning( inspect.stack()[0][3] + ": probleem met herladen data voor dag informatie " + str( item['ID'] ) + " -> " + str(e.args[0]) )

       

        ##########################################################################
        # HOUR processing, date changes needed                                   #
        # there is a maximum period limit in the HOUR range of one month         #
        ##########################################################################

        tic = time.perf_counter()
        list_of_records = list()
        max_timestamp = '1970-01-01 00:00:00' # used to check that er no double records in the list 
        # limit range to dates that exceed the rentention period.
        # delete_limited_date = ( datetime.strptime(end_date,"%Y-%m-%d") - datetime.timedelta(days=1096) ).strftime('%Y-%m-%d')
        try:
            date_list = datetime_delta_lib.create_date_list( hour_start, hour_end, period = 'm', range=1, repeatdate=True ) if run_hour else []

            for date_set in date_list:
                #print("####################", date_set[0], date_set[1] )
                #continue

                # start_date = "2016-10-25" #DEBUG om range fouten te testen
            
                data = solar_edge.get_energy( 
                    api_query_list_of_ids,
                    date_set[0], 
                    date_set[1], 
                    time_unit=solaredge_lib.API_HOUR  #DIFF
                    )
                rt_status_db.timestamp( 111, flog )



                for idx in range( data['sitesEnergy']['count'] ):
 
                    #print ( "siteId[x] = ",  data['sitesEnergy']['siteEnergyList'][idx]['siteId'])
                    list_of_records.clear()
                    try:
                        site_id = data['sitesEnergy']['siteEnergyList'][idx]['siteId']
                        flog.info( inspect.stack()[0][3] + ": gestart met uur data voor site ID " + str( site_id ) + " voor periode " +  str(date_set[0]) + " - "  + str(date_set[1]))
                        db_sql_index_number = solaredge_shared_lib.read_db_index_from_list( site_id, list_of_sites )
                        data_set = data['sitesEnergy']['siteEnergyList'][idx ]['energyValues']['values']
                        #print ( "data_set = ", data_set )

                        for i in range( len(data_set) ):

                            kWh_value = data_set[i]['value']

                            if kWh_value == None:
                                continue # there is no valid data for this timestamp.
                        
                            rec = solaredge_shared_lib.POWER_PRODUCTION_SOLAR_INDEX_REC

                            rec[0] = data_set[i]['date'][:13]+":00:00" # TIMESTAMP
                            
                            #flog.info( str(rec) )

                            if rec[0] <= max_timestamp:                                   # Make sure there is no double value in the list
                                flog.debug( inspect.stack()[0][3] + " skipped timestamp  " + str( rec[0] ) + " all ready processed.")
                                continue
                            max_timestamp = rec[0] 
                            

                            rec[1] = db_sql_index_number + 2                              # TIMEPERIOD_ID
                            rec[2] = 1                                                    # POWER_SOURCE_ID set to Solar Edge ID, default to 0.

                            #tariff_index = 0
                            if tariff_index == 0:
                                rec[3] = round(  (kWh_value  / 1000 ), 3 ) # PRODUCTION_KWH_HIGH
                                rec[4] = 0                                 # PRODUCTION_KWH_LOW
                            else:
                                # get the low and high tariff pct's
                                high_tariff_pct, low_tariff_pct = power_tariff_lib.get_hour_percentages( rec[0], tariff_set=tariff_index )

                                # multiply by percentage and convert Wh to kWh.
                                rec[3] = round( ( (kWh_value * high_tariff_pct) / 1000 ), 3 ) # PRODUCTION_KWH_HIGH
                                rec[4] = round( ( (kWh_value * low_tariff_pct ) / 1000 ), 3 ) # PRODUCTION_KWH_LOW

                            flog.debug( inspect.stack()[0][3] + " record added = : " + str( rec ) )

                            list_of_records.append ( rec.copy() )

                    except Exception as e:
                        rt_status_db.timestamp( 112, flog )
                        flog.warning( inspect.stack()[0][3] + ": probleem met herladen data voor uur informatie " + str( item['ID'] ) + " -> " + str(e.args[0]) )

                    # set the totals of high, low en both
                    solaredge_shared_lib.recalculate_totals( list_of_records )

                    # delete records from list that are to old
                    delete_limited_date = ( datetime.datetime.strptime(today_date,"%Y-%m-%d") - datetime.timedelta(days=1096) ).strftime('%Y-%m-%d')

                    clean_list = list()
                    for rec in list_of_records:
                        if rec[0][0:10] < delete_limited_date:
                            continue
                        else:
                            clean_list.append ( rec )

                    list_of_records.clear() # give memory back

                    # make a string of SQL statements
                    sql_script = solaredge_shared_lib.generate_sql_text ( clean_list, flog )

                    #power_production_solar_db.excute('delete from powerproduction_solar')
                    #####################

                    #Bulk processing is about 40% faster then record for record.
                    try:
                        power_production_solar_db.executescript( sql_script )
                    except Exception as e:
                        flog.warning( inspect.stack()[0][3] + ": bulk update uur gefaald, record voor record worden verwerkt." + str(e.args[0]) )
                        idx = 0 #do failsave
                        while idx < len( clean_list ):
                            sql_script = solaredge_shared_lib.generate_sql_text ( clean_list, flog , first_idx=idx, last_idx=idx )
                            power_production_solar_db.executescript( sql_script )
                            idx += 1

            toc = time.perf_counter()
            flog.info( inspect.stack()[0][3] + ": " + str( len(clean_list) ) + " uur records verwerkt in " + f"{toc - tic:0.3f} seconden." )
        except Exception as e:
            flog.warning( inspect.stack()[0][3] + ": probleem met herladen data voor uur informatie " + str( item['ID'] ) + " -> " + str(e.args[0]) )


        ##########################################################################
        # MINUTE processing, date range changes needed                           #
        # there is a maximum period limit in the HOUR range of one month         #
        ##########################################################################

        tic = time.perf_counter()
        list_of_records = list()
        max_timestamp = '1970-01-01 00:00:00' # used to check that er no double records in the list 
        # limit range to dates that exceed the rentention period.
        # delete_limited_date = ( datetime.strptime(end_date,"%Y-%m-%d") - datetime.timedelta(days=1096) ).strftime('%Y-%m-%d')
        try:

            date_list = datetime_delta_lib.create_date_list( minute_start, minute_end, period = 'm', range=1, repeatdate=True ) if run_minute else []

            for date_set in date_list:
                #print("####################", date_set[0], date_set[1] )
                #continue

                # start_date = "2016-10-25" #DEBUG om range fouten te testen
            
                data = solar_edge.get_energy( 
                    api_query_list_of_ids,
                    date_set[0], 
                    date_set[1], 
                    time_unit=solaredge_lib.API_MINUTE #DIFF
                    )
                rt_status_db.timestamp( 111, flog )

                for idx in range( data['sitesEnergy']['count'] ):
 
                    #print ( "siteId[x] = ",  data['sitesEnergy']['siteEnergyList'][idx]['siteId'])
                    list_of_records.clear()

                    try:
                        site_id = data['sitesEnergy']['siteEnergyList'][idx]['siteId']
                        flog.info( inspect.stack()[0][3] + ": gestart met minuut data voor site ID " + str( site_id ) + " voor periode " +  str(date_set[0]) + " - "  + str(date_set[1]))
                        db_sql_index_number = solaredge_shared_lib.read_db_index_from_list( site_id, list_of_sites )
                        data_set = data['sitesEnergy']['siteEnergyList'][idx ]['energyValues']['values']
                        #print ( "data_set = ", data_set )

                        for i in range( len(data_set) ):

                            kWh_value = data_set[i]['value']

                            if kWh_value == None:
                                continue # there is no valid data for this timestamp.
                        
                            rec = solaredge_shared_lib.POWER_PRODUCTION_SOLAR_INDEX_REC

                            rec[0] = data_set[i]['date'][:16]+":00" # TIMESTAMP
                            
                            #flog.info( str(rec) )
                            
                            if rec[0] <= max_timestamp:                                   # Make sure there is no double value in the list
                                flog.debug( inspect.stack()[0][3] + " skipped timestamp  " + str( rec[0] ) + " all ready processed.")
                                continue
                            max_timestamp = rec[0] 

                            rec[1] = db_sql_index_number + 1                              # TIMEPERIOD_ID
                            rec[2] = 1                                                    # POWER_SOURCE_ID set to Solar Edge ID, default to 0.

                            #tariff_index = 0
                            if tariff_index == 0:
                                rec[3] = round(  (kWh_value  / 1000 ), 3 ) # PRODUCTION_KWH_HIGH
                                rec[4] = 0                                 # PRODUCTION_KWH_LOW
                            else:
                                # get the low and high tariff pct's
                                high_tariff_pct, low_tariff_pct = power_tariff_lib.get_hour_percentages( rec[0], tariff_set=tariff_index )
                                # multiply by percentage and convert Wh to kWh.
                                rec[3] = round( ( (kWh_value * high_tariff_pct) / 1000 ), 3 ) # PRODUCTION_KWH_HIGH
                                rec[4] = round( ( (kWh_value * low_tariff_pct ) / 1000 ), 3 ) # PRODUCTION_KWH_LOW

                            flog.debug( inspect.stack()[0][3] + " record added = : " + str( rec ) )

                            list_of_records.append ( rec.copy() )

                    except Exception as e:
                        rt_status_db.timestamp( 112, flog )
                        flog.warning( inspect.stack()[0][3] + ": probleem met herladen data voor minuut informatie " + str( item['ID'] ) + " -> " + str(e.args[0]) )

                    # set the totals of high, low en both
                    solaredge_shared_lib.recalculate_totals( list_of_records )

                    # delete records from list that are to old
                    delete_limited_date = ( datetime.datetime.strptime(today_date,"%Y-%m-%d") - datetime.timedelta(days=31) ).strftime('%Y-%m-%d')

                    clean_list = list()
                    for rec in list_of_records:
                        if rec[0][0:10] < delete_limited_date:
                            continue
                        else:
                            clean_list.append ( rec )

                    list_of_records.clear() # give memory back

                    # make a string of SQL statements
                    sql_script = solaredge_shared_lib.generate_sql_text ( clean_list, flog )

                    #power_production_solar_db.excute('delete from powerproduction_solar')
                    #####################

                    #Bulk processing is about 40% faster then record for record.
                    try:
                        power_production_solar_db.executescript( sql_script )
                    except Exception as e:
                        flog.warning( inspect.stack()[0][3] + ": bulk update minuten gefaald, record voor record worden verwerkt." + str(e.args[0]) )

                        idx = 0
                        while idx < len( clean_list ):
                            sql_script = solaredge_shared_lib.generate_sql_text ( clean_list, flog , first_idx=idx, last_idx=idx )
                            power_production_solar_db.executescript( sql_script )
                            idx += 1

            toc = time.perf_counter()
            flog.info( inspect.stack()[0][3] + ": " + str( len(clean_list) ) + " minuten records verwerkt in " + f"{toc - tic:0.3f} seconden." )
        except Exception as e:
            flog.warning( inspect.stack()[0][3] + ": probleem met herladen data voor minuten informatie " + str( item['ID'] ) + " -> " + str(e.args[0]) )

        ##########################################################################
        # Recalculate the running totals from the start of what was reloaded to  #
        # the end of the table, starting at the totals of the record before it.  #
        # Records before the reloaded part and the values are not changed.       #
        ##########################################################################
        try:
            for site_id in api_query_list_of_ids:
                index_number = solaredge_shared_lib.read_db_index_from_list( site_id, list_of_sites )
                for period_offset, first_date, used in ( ( 1, minute_start, run_minute ), ( 2, hour_start, run_hour ), ( 3, day_start, True ),
                                                          ( 4, month_start, True ), ( 5, year_start, True ) ):
                    if used == True:
                        count = rechain_totals( index_number + period_offset, first_date )
                        flog.info( inspect.stack()[0][3] + ": totalen herberekend voor site ID " + str( site_id ) + " periode " +
                                   str( index_number + period_offset ) + " vanaf " + first_date + ": " + str( count ) + " records." )
        except Exception as e:
            flog.error( inspect.stack()[0][3] + ": herberekenen van de totalen gefaald -> " + str( e ) )
            sys.exit( 1 )

        # end of reloadsites function.
        sys.exit( 0 )

    #####################################################
    # get the number of sites belonging by the API key  #
    # add the content to a JSON dict and save the       #
    # result to the config database.                    #
    #####################################################
    if args.savesites == True:

        flog.info( inspect.stack()[0][3] + ": sitelist aanvraag gestart.")

        # get rid of inactive sites and such.
        solaredge_shared_lib.clean_config_db( config_db=config_db, flog=flog ) 

        list_of_sites = list()
        list_of_sites = solaredge_shared_lib.load_list_of_sites_from_config_db( db=config_db, flog=flog )
       
        try:
            data = solar_edge.get_site_list()
            flog.debug( inspect.stack()[0][3] + ": data van de API =" + str( data ))
            rt_status_db.timestamp( 111, flog )
            json_id_list = json_lib.json_extract( data, 'id' ) # find al site id's (could be more then 1).
            json_id_list.sort()

        except Exception as e:
            rt_status_db.timestamp( 112, flog )
            flog.critical( inspect.stack()[0][3] + ": JSON probleem tijdens het lezen " + str(e.args[0]) )
            sys.exit(1)

        if json_id_list == []:
            flog.warning( inspect.stack()[0][3] + ": API key heeft geen sites, gestopt." )
            sys.exit(1)
        flog.debug(inspect.stack()[0][3]+": gevonden sites id's " + str( json_id_list ) )

        #debug
        #json_id_list.append( 1 ) #TODO remove for prod.
        #json_id_list.append( 100 ) #TODO
        """
        json_id_list.append( 1 )
        json_id_list.append( 100 )
        json_id_list.append( 3 )
        json_id_list.append( 200 )
        json_id_list.append( 33333 )
        json_id_list.append( 4 )
        json_id_list.append( 41 )
        json_id_list.append( 42 )
        """

        # check if there is an entry with the site ID in the list of sites
        # if not add the entry.

        #print( "## json_id_list=" + str(json_id_list) )

        for id in json_id_list:

            if solaredge_shared_lib.find_id_in_list( id, list_of_sites ) == False:
                #print( "#id add=" + str(id) )
                # site does not exist
                se_data = data_struct_lib.solaredge_site_config
                se_data_copy = se_data.copy() # make copy of the object
                se_data_copy['ID'] = id
                se_data_copy['SITE_ACTIVE'] = True
                #se_data_copy ['P1MON_DB_INDEX_BASE'] = 30 #TEST
                list_of_sites.append( se_data_copy  )
                
                flog.info(inspect.stack()[0][3]+": site id toegevoegd -> " + str(id) )

                # sort the list by ID nummber
                list_of_sites = sorted( list_of_sites, key = lambda item: item['ID'] )
            else:
                flog.debug(inspect.stack()[0][3]+": site id " + str(id) + " niet toegevoegd omdat deze al bestaat.")

        #json_id_list.remove( id )


        # check if the entries in de site list have a SQL DB index number
        # the Solar Edge SQL DB index range is 20 - 90 with an increment of 10 
        # make a buffer of available numbers.
        sql_index_numbers_buffer = solaredge_shared_lib.SQL_INDEX_NUMBERS

        # remove numbers from buffer when already used.
        for item in list_of_sites:
            try:
                sql_index_numbers_buffer.remove( item['DB_INDEX'] ) # removes from predefined list
            except:
                pass

        # add first free sql index number to list of Solar Edge site ID's
        for item in list_of_sites:
            if item['DB_INDEX'] == 0:
                try:
                    item['DB_INDEX'] = sql_index_numbers_buffer[0]
                    del sql_index_numbers_buffer[0]
                except:
                    flog.warning( inspect.stack()[0][3] + ": toevoegen van SQL index gefaald voor Solar Edge site ID " + str(se_data_copy['ID']) )

        #print ( sql_index_numbers_buffer )
        #print ( list_of_sites )

        solaredge_shared_lib.save_list_of_sites_to_config_db( config_db, list_of_sites, flog ) 
        # also set the dates with a call to the API
        list_of_sites = solaredge_shared_lib.arg_dates_function( solar_edge, flog=flog, list_of_sites=list_of_sites, status_db=rt_status_db )
        solaredge_shared_lib.save_list_of_sites_to_config_db( config_db, list_of_sites, flog ) 

        #flog.info( inspect.stack()[0][3] + ": volgende site id's zijn gevonden: "  + str( json_id_list ) )

        # end of sitelist function
        sys.exit( 0 )

    ################################################
    # delete the config                            #
    # add the content to a JSON dict and save the  #
    # result to the config database.               #
    ################################################
    if args.removesites == True:
        try:
            config_db.strset( "" , 140, flog )
        except Exception as e:
            flog.critical( inspect.stack()[0][3] + ": configuratie van sites kan niet worden gewist -> " + str(e.args[0]) )
            sys.exit( 1)

        flog.info (inspect.stack()[0][3]+": configuratie van sites gewist." )
        sys.exit( 0 ) 

    ##################################################
    # add start and end dates to the found site id's #
    ##################################################
    if args.datessites == True:

        # get rid of inactive sites and such.
        solaredge_shared_lib.clean_config_db( config_db=config_db, flog=flog ) 

        list_of_sites = solaredge_shared_lib.load_list_of_sites_from_config_db( db=config_db, flog=flog )
        list_of_sites = solaredge_shared_lib.arg_dates_function( solar_edge, flog=flog , list_of_sites=list_of_sites, status_db=rt_status_db)
        solaredge_shared_lib.save_list_of_sites_to_config_db( config_db, list_of_sites, flog ) 
        rt_status_db.timestamp( 111, flog )
        sys.exit( 0 )

    flog.info( inspect.stack()[0][3] + ": gestopt zonder uitgevoerde acties, geef commandline opties op." )
    sys.exit ( 1 ) # should be an error when there are no options given.

########################################################
# close program when a signal is recieved.             #
########################################################
def saveExit(signum, frame):
    flog.info(inspect.stack()[0][3]+" SIGINT ontvangen, gestopt.")
    signal.signal(signal.SIGINT, original_sigint)
    sys.exit(0)

########################################################
# init                                                 #
########################################################
if __name__ == "__main__":
    global process_bg 
    try:
        os.umask( 0o002 )
        flog = logger.fileLogger( const.DIR_FILELOG + prgname + ".log" , prgname)    
        flog.setLevel( logger.logging.INFO )
        flog.consoleOutputOn( True )
    except Exception as e:
        print ("critical geen logging mogelijke, gestopt.:" + str(e.args[0]))
        sys.exit(1)

    original_sigint = signal.getsignal(signal.SIGINT)
    signal.signal(signal.SIGINT, saveExit)
    Main(sys.argv[1:])
