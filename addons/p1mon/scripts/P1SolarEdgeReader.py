# run manual with ./P1SolarEdgeReader

import const
import datetime
import datetime_delta_lib
import filesystem_lib
import inspect
import logger
import os
import power_tariff_lib
import pwd
import signal
import sqldb
import sys
import time
import time_slot_lib
import solaredge_lib
import solaredge_shared_lib
import makeLocalTimeString 
from dateutil.relativedelta import relativedelta

# programme name.
prgname = 'P1SolarEdgeReader'

config_db                   = sqldb.configDB()
rt_status_db                = sqldb.rtStatusDb()
power_production_solar_db   = sqldb.powerProductionSolarDB()

LOOP_TIMEOUT_IN_SEC         = 1 #30

# SolarEdge Monitoring API V2: every API call costs one credit and plans have a
# monthly credit quota (Free tier: 2000 credits/month, 10 calls/minute). V2 limits the
# time window per call: 12 hours of 15 minute data, 24 hours of hour data.
#
# LEAN_MODE = True (default), about 36 credits a day per site, roughly 1100 a month:
#   every poll   15 minute data of the last 11.5 hours (1 call), the hour records are
#                added up from those 15 minute records in the database (0 calls) and the
#                day data of yesterday and today is read (1 call).
#   once a day   at the last poll (21:50) also the month and year data (2 calls), and at
#                the first poll after the program started.
#   after a stop the 15 minute window is extended back to the last record in the database,
#                at most LEAN_MAX_BACKFILL_HOURS, so there are no gaps.
#   Credits per month per site, measured in a simulation (day data at every poll):
#   smart updates on : 120 min = 600, 90 min = 780, 60 min = 1080 (default), 45 min = 1380,
#                      30 min = 2040. With DAY_EVERY_N_POLLS = 2: 45 min = 1080, 30 min = 1560.
#   smart updates off: the program polls day and night, 120 min = 780, 60 min = 1500.
#
# LEAN_MODE = False, all five resolutions are read from the API at every poll, 8 to 9
#   calls per poll. Credits per month per site with smart updates on (P1Monitor default,
#   no polling from 22:00 to 06:00, with the final poll below) / with smart updates off:
#   60 min = 4600 / 6500, 120 min = 2400 / 3200, 240 min = 1300 / 1600, 360 min = 1050 / 1100.
#
# Every (re)start of this program polls once at once. Restart after changing a value.
LEAN_MODE                   = True
POLL_INTERVAL_MINUTES       = 60 if LEAN_MODE else 240
# The web page (config items 908 poll interval and 909 lean mode) overrides the two values above.
# These are used when the database does not have the items or the values are wrong.
LEAN_MODE_FILE              = LEAN_MODE
POLL_INTERVAL_MINUTES_FILE  = POLL_INTERVAL_MINUTES

# LEAN_MODE: time window of the 15 minute data of every poll, one call. Keep this below 12
# hours, because the window is rounded down to a whole 15 minutes.
LEAN_MINUTE_WINDOW_MINUTES  = 690
LEAN_MAX_BACKFILL_HOURS     = 48

# LEAN_MODE: read the day data (yesterday and today) at every N-th poll, 1 is every poll.
DAY_EVERY_N_POLLS           = 1

# P1Monitor smart updates (switch on the SolarEdge web page) do not poll outside these
# hours, local time of this machine: 6 means from 06:00, 21 means until 21:59.
SMART_FIRST_HOUR            = 6
SMART_LAST_HOUR             = 21

# With smart updates on, make one more poll in the last time slot of the day (at xx:50 of
# SMART_LAST_HOUR) so the day total is complete, because the poll interval alone can leave
# the last hours of sun unpolled until the next morning. Costs 8 to 9 credits a day, about
# 270 a month. Set to False to save those credits.
SMART_FINAL_POLL            = True


def smart_window_open( now ):
    """True when smart updates allow polling at this time of the day."""
    return SMART_FIRST_HOUR <= now.hour <= SMART_LAST_HOUR


def poll_due( now, last_poll_time, smart_on ):
    """True when this time slot has to poll the SolarEdge API.
    now is a datetime, last_poll_time a timestamp, smart_on the smart updates switch."""
    if ( now.timestamp() - last_poll_time ) >= ( POLL_INTERVAL_MINUTES * 60 ) - 60:
        return True
    if smart_on and SMART_FINAL_POLL:
        final_slot_start = now.replace( hour=SMART_LAST_HOUR, minute=50, second=0, microsecond=0 )
        if now >= final_slot_start and last_poll_time < final_slot_start.timestamp():
            return True
    return False


def apply_settings_from_config( config_db, flog=None ):
    """The web page sets LEAN_MODE (config 909) and POLL_INTERVAL_MINUTES (config 908). Items that are
    missing or wrong keep the value of this file. Without lean mode the interval is at least 240 minutes,
    because every poll then costs 8 to 9 credits."""
    global LEAN_MODE, POLL_INTERVAL_MINUTES
    lean, interval = LEAN_MODE_FILE, POLL_INTERVAL_MINUTES_FILE
    try:
        value = str( config_db.strget( 909, flog )[1] ).strip()
        if value in ( '0', '1' ):
            lean = ( value == '1' )
    except Exception:
        pass
    try:
        value = int( config_db.strget( 908, flog )[1] )
        if 15 <= value <= 1440:
            interval = value
    except Exception:
        pass
    if lean == False and interval < 240:
        interval = 240
    if lean != LEAN_MODE or interval != POLL_INTERVAL_MINUTES:
        if flog != None:
            flog.info( inspect.stack()[0][3] + ": instellingen: lean modus = " + str( lean ) + ", poll interval = " + str( interval ) + " minuten." )
        LEAN_MODE, POLL_INTERVAL_MINUTES = lean, interval


def full_poll_due( now, smart_on, last_full_poll_date ):
    """LEAN_MODE: True for the last poll of the day, month and year data are read at that poll.
    That is the final poll of the smart update window, or else the poll after which the next one
    falls after the end of the day (or of the smart update window)."""
    if last_full_poll_date == now.date():
        return False
    if smart_on and SMART_FINAL_POLL:
        return now.hour == SMART_LAST_HOUR and now.minute >= 50
    following = now + datetime.timedelta( minutes=POLL_INTERVAL_MINUTES )
    if following.date() != now.date():
        return True
    return smart_on and following.hour > SMART_LAST_HOUR


def lean_minute_window( now, meta_data ):
    """LEAN_MODE: [start, end] as 'YYYY-MM-DD HH:MM' of the 15 minute data to read. Normally the last
    LEAN_MINUTE_WINDOW_MINUTES, back to one hour before the newest record in the database after a stop."""
    start = now - datetime.timedelta( minutes=LEAN_MINUTE_WINDOW_MINUTES )
    last  = [ item.get( 'LAST_MINUTE_TS' ) for item in meta_data ]
    if len( last ) > 0 and all( last ):
        oldest_newest = datetime.datetime.strptime( min( last )[0:16], '%Y-%m-%d %H:%M' )
        start = min( start, oldest_newest - datetime.timedelta( hours=1 ) ) # SolarEdge can add values late.
    elif len( last ) > 0:
        start = now - datetime.timedelta( hours=24 )                         # a site without data yet.
    start = max( start, now - datetime.timedelta( hours=LEAN_MAX_BACKFILL_HOURS ) )
    start = start.replace( minute=( start.minute // 15 ) * 15, second=0, microsecond=0 )
    return start.strftime( '%Y-%m-%d %H:%M' ), now.strftime( '%Y-%m-%d %H:%M' )


def derive_hour_data_from_minutes( site_ids, list_of_sites, first_date, last_date ):
    """LEAN_MODE: the same structure as api.get_energy(), with the hour values added up from the
    15 minute records in the database. Wh values, the hour block converts them like API values."""
    site_list = list()
    for site_id in site_ids:
        db_index = solaredge_shared_lib.read_db_index_from_list( site_id, list_of_sites )
        sql = "select substr(TIMESTAMP,1,13), sum(PRODUCTION_KWH_HIGH + PRODUCTION_KWH_LOW) from " + const.DB_POWERPRODUCTION_SOLAR_TAB +\
              " where power_source_id=1 and TIMEPERIOD_ID=" + str( db_index + 1 ) +\
              " and substr(TIMESTAMP,1,10) >= '" + str( first_date )[0:10] + "' and substr(TIMESTAMP,1,10) <= '" + str( last_date )[0:10] + "'" +\
              " group by substr(TIMESTAMP,1,13) order by 1"
        values = list()
        for hour, kwh in power_production_solar_db.select_rec( sql ):
            values.append( { 'date': hour + ":00:00", 'value': round( float( kwh ) * 1000, 1 ) } )
        site_list.append( { 'siteId': site_id, 'energyValues': { 'values': values } } )
    return { 'sitesEnergy': { 'count': len( site_list ), 'siteEnergyList': site_list } }


def Main( argv ): 

    my_pid = os.getpid()

    flog.info( "Start van programma met process id " + str(my_pid) )
    flog.info( inspect.stack()[0][3] + ": wordt uitgevoerd als user -> " + pwd.getpwuid( os.getuid() ).pw_name )

    ###################################
    # init stuff                      #
    ###################################
    apikey   = ""     # API key decoded to a string
    api      = None   # Object to retrieve API based data

    ####################################
    # open van config status database  #
    ####################################
    try:
        config_db.init(const.FILE_DB_CONFIG,const.DB_CONFIG_TAB)
    except Exception as e:
        flog.critical( inspect.stack()[0][3] + ": database niet te openen(1)." + const.FILE_DB_CONFIG + ") melding:" + str(e.args[0]) )
        sys.exit(1)
    flog.info( inspect.stack()[0][3]+": database tabel " + const.DB_CONFIG_TAB + " succesvol geopend.")

    try:
        rt_status_db.init(const.FILE_DB_STATUS,const.DB_STATUS_TAB)
    except Exception as e:
        flog.critical( inspect.stack()[0][3]+": Database niet te openen(2)."+const.FILE_DB_STATUS+") melding:"+str(e.args[0]))
        sys.exit(1)
    flog.info( inspect.stack()[0][3]+": database tabel " + const.DB_STATUS_TAB + " succesvol geopend.")

    # open van power production database for the solar data
    try:
        power_production_solar_db.init( const.FILE_DB_POWERPRODUCTION , const.DB_POWERPRODUCTION_SOLAR_TAB, flog )
    except Exception as e:
        flog.critical( inspect.stack()[0][3] + ": Database niet te openen(3)." + const.FILE_DB_POWERPRODUCTION + " melding:" + str(e.args[0]) )
        sys.exit(1)
    flog.info( inspect.stack()[0][3] + ": database tabel " + const.DB_POWERPRODUCTION_SOLAR_TAB + " succesvol geopend." )

    filesystem_lib.set_file_permissions(filepath=const.FILE_DB_POWERPRODUCTION, permissions="664" )

    # power_production_solar_db.excute("delete from powerproduction_solar where power_source_id=1 and TIMEPERIOD_ID = 41 and TIMESTAMP > '2010-03-13 14:00:00';")

    ######################################################
    # Main loop                                          #
    ######################################################
    time_out_in_seconds = 0 
    last_poll_time      = 0.0   # time of the last API poll, 0 so the first slot always runs.
    poll_counter        = 0     # LEAN_MODE: number of polls since the program started.
    startup_poll_done   = False # LEAN_MODE: the first poll after the start reads month and year as well.
    last_final_poll_date = None # LEAN_MODE: day on which the month and year data of the last poll were read.
    list_of_time_slots_solar = [[5,19],[20,34],[35,49],[50,59]] # start 5 minutes after the data should be uploaded and available from the API
    ts_selector              = time_slot_lib.time_slot_selector( flog=flog, time_slots_list=list_of_time_slots_solar )

    while True:
        time.sleep(time_out_in_seconds) 
        #print("time_out_in_seconds = ", time_out_in_seconds)

        apply_settings_from_config( config_db, flog )
        smart_on = False
        try:
            _id, smart_api_calls, _label = config_db.strget( 146, flog )
            if int(smart_api_calls) == 1:
                smart_on = True
                if not smart_window_open( datetime.datetime.now() ):
                    flog.debug( inspect.stack()[0][3] + ": slimme updates staat aan, geen updates tijdens de nacht/donker uren." )
                    time_out_in_seconds = LOOP_TIMEOUT_IN_SEC # without this the loop spins at full speed when started at night.
                    continue
        except Exception as e:
            flog.warning( inspect.stack()[0][3] + ": slimme API calls configuratie fout -> " + str(e.args[0]) )

        """
        tariff_index = int(1)
        try:
            _id, tariff_type, _label = config_db.strget( 143, flog ) 
            tariff_index = int(tariff_type)
            flog.debug(inspect.stack()[0][3]+": hoog/laag berekend tarief is " + str( tariff_index ) )
        except Exception as e:
            flog.warning( inspect.stack()[0][3] + ":  hoog/laag berekend tarief kon niet worden gelezen, tarief hoog wordt gebruikt -> " + str(e.args[0]) ) 
        """

        ######################################################
        # only process data in the 15 minute time slots.     #
        ######################################################
        #flog.setLevel( logger.logging.DEBUG )
        if ts_selector.timeslot() == True:
        #if True: # TEST

            # V2 credit saving, skip this slot when the last poll was too recent.
            if not poll_due( datetime.datetime.now(), last_poll_time, smart_on ):
                flog.debug( inspect.stack()[0][3] + ": poll interval van " + str( POLL_INTERVAL_MINUTES ) + " minuten nog niet verstreken." )
                time_out_in_seconds = LOOP_TIMEOUT_IN_SEC
                continue
            
            #flog.setLevel( logger.logging.INFO )

            # get rid of inactive sites and such.
            solaredge_shared_lib.clean_config_db( config_db=config_db, flog=flog ) 

            meta_data = get_meta_site_data()
            flog.debug( inspect.stack()[0][3] + ": meta data set van actieve sites (basis)" + str( meta_data ) )

        
            # check if we any site(s) id's else stop.
            if len( meta_data ) == 0:
                flog.warning( inspect.stack()[0][3] + ": geen verwerking. Er zijn geen site(s) geconfigureerd." ) 
                continue

            tariff_index = int(1)
            try:
                _id, tariff_type, _label = config_db.strget( 143, flog ) 
                tariff_index = int(tariff_type)
                flog.debug(inspect.stack()[0][3]+": hoog/laag berekend tarief is " + str( tariff_index ) )
            except Exception as e:
                flog.warning( inspect.stack()[0][3] + ":  hoog/laag berekend tarief kon niet worden gelezen, tarief hoog wordt gebruikt -> " + str(e.args[0]) ) 

            meta_data = set_api_timestamps( meta_data )
            flog.debug( inspect.stack()[0][3] + ": meta data set van actieve sites (timestamp) " + str( meta_data ) )

            
            # get smallest start date from meta data, needed because we do one api calls for multiple sites that could have
            # different start dates 
            start_date = get_smalest_timestamp( meta_data )
            #end_date = makeLocalTimeString.makeLocalTimeString( mode='short' ) # use current time for the end date in the API call.
            # add a day to make sure we get the minute data, the API seems to be changed.
            end_date = (datetime.datetime.now() + relativedelta(days=1)).strftime("%Y-%m-%d") 
            #
            #end_date = a + relativedelta(days=1)
            #.datetime.strftime("%Y-%m-%d")

            #sys.exit() 

            #t = time.localtime().relativedelta( days=1 )

            #flog.info( inspect.stack()[0][3] + ": gestart voor periode van " + start_date + " tot " + end_date )

            api_query_list_of_ids = get_site_ids( meta_data )
            #print( api_query_list_of_ids )
            #print ("#=", start_date, end_date )

            #sys.exit()

            # DEBUG 
            #start_date = "2021-03-13"
            #end_date   = "2021-05-13"
            # end DEBUG

            ######################################################
            # do check to see if parameter(s) or settings have   #
            # changed.                                           #
            ######################################################
            #flog.setLevel( logger.logging.DEBUG )
            apikey, api = check_and_set_api_key( apikey=apikey, api=api )
            #flog.setLevel( logger.logging.INFO )

            #print("api", api )
            #print("apikey", apikey )

            if api is None:
                flog.warning( inspect.stack()[0][3] + ": geen SolarEdge V2 credentials (Fleet Access API key of OAuth bestand " + solaredge_lib.OAUTH_FILE + ").")
                time_out_in_seconds = LOOP_TIMEOUT_IN_SEC
                continue

            last_poll_time = time.time()
            now            = datetime.datetime.now()
            poll_counter  += 1
            final_due      = LEAN_MODE and full_poll_due( now, smart_on, last_final_poll_date )
            full_poll      = ( not LEAN_MODE ) or final_due or ( not startup_poll_done )
            day_due        = ( not LEAN_MODE ) or full_poll or ( ( poll_counter - 1 ) % DAY_EVERY_N_POLLS == 0 )
            if final_due:
                last_final_poll_date = now.date()
            startup_poll_done = True
            site_id        = 0           # used in the log messages of the except handlers
            clean_list     = list()      # idem, avoids a NameError when a period has no data

            ######################################################
            # minute processing                                  #
            ######################################################
            tic = time.perf_counter()
            list_of_records = list()
            max_timestamp   = '1970-01-01 00:00:00' # used to check that er no double records in the list 
            # limit range to dates that exceed the retention period.
            # delete_limited_date = ( datetime.strptime(end_date,"%Y-%m-%d") - datetime.timedelta(days=1096) ).strftime('%Y-%m-%d')
            try:

                list_of_sites   = solaredge_shared_lib.load_list_of_sites_from_config_db( db=config_db, flog=flog )
                if LEAN_MODE:
                    date_list   = [ list( lean_minute_window( now, meta_data ) ) ]
                else:
                    date_list   = datetime_delta_lib.create_date_list( start_date, end_date, period = 'd', range=31, repeatdate=True )
                flog.debug( inspect.stack()[0][3] + ": date_list=" + str( date_list) )

                for date_set in date_list:

                    # start_date = "2016-10-25" #DEBUG om range fouten te testen
                    #date_set[1] = "2025-06-09" # TEST DATA
                    flog.debug( inspect.stack()[0][3] + ": start date=" + str( date_set[0]) + " stop date=" + str( date_set[1]) )

                    try:
                        data = api.get_energy( 
                            api_query_list_of_ids,
                            date_set[0], 
                            date_set[1], 
                            time_unit=solaredge_lib.API_MINUTE #DIFF
                            )
                        rt_status_db.timestamp( 111, flog )
                    except Exception as e:
                        flog.warning( inspect.stack()[0][3] + ": probleem met laden van data via de SolarEdge API -> " + str(e.args[0]) )
                        time_out_in_seconds = LOOP_TIMEOUT_IN_SEC    
                        continue
                     
                    #print( data )
                    #sys.exit() 

                    for idx in range( data['sitesEnergy']['count'] ):
    
                        #print ( "siteId[x] = ",  data['sitesEnergy']['siteEnergyList'][idx]['siteId'])
                        list_of_records.clear()

                        try:
                            site_id = data['sitesEnergy']['siteEnergyList'][idx]['siteId']
                            db_sql_index_number = solaredge_shared_lib.read_db_index_from_list( site_id, list_of_sites )
                            flog.info( inspect.stack()[0][3] + ": gestart met minuut data voor site ID " + str( site_id ) +\
                                 " met DB index " +  str( db_sql_index_number ) + " voor periode " +  str(date_set[0]) + " - "  + str(date_set[1]))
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
                            flog.warning( inspect.stack()[0][3] + ": probleem met herladen data voor minuut informatie " + str( site_id ) + " -> " + str(e.args[0]) )

                        ####################################################
                        # find previous total values from the SQL database #
                        ####################################################

                        tmp_total_high_offset = 0
                        tmp_total_low_offset  = 0
                        try:
                            start_date_from_api = str( list_of_records[0][0] ) # the oldest timestamp from the API
                            db_index_number_tmp = str( db_sql_index_number + 1 ) # MINUTE
                            
                            sql_timestamp = "select timestamp, PRODUCTION_KWH_HIGH_TOTAL, PRODUCTION_KWH_LOW_TOTAL from " +\
                                 const.DB_POWERPRODUCTION_SOLAR_TAB +\
                                 " where power_source_id=1 and TIMEPERIOD_ID=" + db_index_number_tmp +\
                                 " and timestamp == ( select max(timestamp) from " +\
                                 const.DB_POWERPRODUCTION_SOLAR_TAB + \
                                 " where power_source_id=1 and TIMEPERIOD_ID=" +\
                                 db_index_number_tmp + " and timestamp < '" + start_date_from_api + "')"
                            
                            #flog.debug( inspect.stack()[0][3] + ": sql = " + sql_timestamp )
                            record = power_production_solar_db.select_rec( sql_timestamp )
                            tmp_total_high_offset = float(record[0][1])
                            tmp_total_low_offset  = float(record[0][2])
                            flog.debug( inspect.stack()[0][3] + ": tmp_total_high_offset = " + str(tmp_total_high_offset) +\
                                                                 " tmp_total_low_offset=" + str(tmp_total_low_offset) )
                        except Exception as e:
                            flog.info( inspect.stack()[0][3] + ": geen eerder record gevonden voor totaal waarden, 0 wordt gebruikt als waarde." )

                        ##############################################
                        # determine the totals for the found site ID #
                        # set the totals of high, low en both        #
                        ##############################################
                        solaredge_shared_lib.recalculate_totals( list_of_records,
                            total_high_offset=tmp_total_high_offset ,
                            total_low_offset=tmp_total_low_offset, 
                            flog=flog )

                        # delete records from list that are to old
                        delete_limited_date = ( datetime.datetime.strptime(end_date,"%Y-%m-%d") - datetime.timedelta(days=31) ).strftime('%Y-%m-%d')

                        clean_list = list()
                        for rec in list_of_records:
                            if rec[0][0:10] < delete_limited_date:
                                continue
                            else:
                                clean_list.append ( rec )

                        list_of_records.clear() # give memory back

                        # make a string of SQL statements
                        sql_script = solaredge_shared_lib.generate_sql_text ( clean_list, flog )
                        #print("clean_list 1", clean_list)

                        #print( sql_script )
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
              
                if 'clean_list' in locals():
                    flog.info( inspect.stack()[0][3] + ": " + str( len(clean_list) ) + " minuten records verwerkt in " + f"{toc - tic:0.3f} seconden." )

            except Exception as e:
                flog.warning( inspect.stack()[0][3] + ": probleem met herladen data voor minuten informatie " + str( site_id ) + " -> " + str(e.args[0]) )


            ######################################################
            # hour processing                                    #
            ######################################################
            tic = time.perf_counter()
            list_of_records = list()
            max_timestamp   = '1970-01-01 00:00:00' # used to check that er no double records in the list 
            # limit range to dates that exceed the rentention period.
            # delete_limited_date = ( datetime.strptime(end_date,"%Y-%m-%d") - datetime.timedelta(days=1096) ).strftime('%Y-%m-%d')
            try:

                list_of_sites   = solaredge_shared_lib.load_list_of_sites_from_config_db( db=config_db, flog=flog )
                date_list       = datetime_delta_lib.create_date_list( start_date, end_date, period = 'm', range=1, repeatdate=True )
                flog.debug( inspect.stack()[0][3] + ": date_list=" + str( date_list) )

                for date_set in date_list:

                    # start_date = "2016-10-25" #DEBUG om range fouten te testen
                    flog.debug( inspect.stack()[0][3] + ": start date=" + str( date_set[0]) + " stop date=" + str( date_set[1]) )

                    if LEAN_MODE:
                        data = derive_hour_data_from_minutes( api_query_list_of_ids, list_of_sites, date_set[0], date_set[1] )
                    else:
                        data = api.get_energy( 
                            api_query_list_of_ids,
                            date_set[0], 
                            date_set[1], 
                            time_unit=solaredge_lib.API_HOUR #DIFF
                            )
                    rt_status_db.timestamp( 111, flog )

                    for idx in range( data['sitesEnergy']['count'] ):
    
                        #print ( "siteId[x] = ",  data['sitesEnergy']['siteEnergyList'][idx]['siteId'])
                        list_of_records.clear()

                        try:
                            site_id = data['sitesEnergy']['siteEnergyList'][idx]['siteId']
                            db_sql_index_number = solaredge_shared_lib.read_db_index_from_list( site_id, list_of_sites )
                            flog.info( inspect.stack()[0][3] + ": gestart met uur data voor site ID " + str( site_id ) +\
                                 " met DB index " +  str( db_sql_index_number ) + " voor periode " +  str(date_set[0]) + " - "  + str(date_set[1]))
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
                            flog.warning( inspect.stack()[0][3] + ": probleem met herladen data voor minuut informatie " + str( site_id ) + " -> " + str(e.args[0]) )

                        ####################################################
                        # find previous total values from the SQL database #
                        ####################################################
                        tmp_total_high_offset = 0
                        tmp_total_low_offset  = 0
                        try:
                            start_date_from_api = str( list_of_records[0][0] ) # the oldest timestamp from the API
                            db_index_number_tmp = str( db_sql_index_number + 2 ) # HOUR
                            
                            sql_timestamp = "select timestamp, PRODUCTION_KWH_HIGH_TOTAL, PRODUCTION_KWH_LOW_TOTAL from " +\
                                 const.DB_POWERPRODUCTION_SOLAR_TAB +\
                                 " where power_source_id=1 and TIMEPERIOD_ID=" + db_index_number_tmp +\
                                 " and timestamp == ( select max(timestamp) from " +\
                                 const.DB_POWERPRODUCTION_SOLAR_TAB + \
                                 " where power_source_id=1 and TIMEPERIOD_ID=" +\
                                 db_index_number_tmp + " and timestamp < '" + start_date_from_api + "')"
                            
                            #flog.debug( inspect.stack()[0][3] + ": sql = " + sql_timestamp )
                            record = power_production_solar_db.select_rec( sql_timestamp )
                            tmp_total_high_offset = float(record[0][1])
                            tmp_total_low_offset  = float(record[0][2])
                            flog.debug( inspect.stack()[0][3] + ": tmp_total_high_offset = " + str(tmp_total_high_offset) +\
                                                                 " tmp_total_low_offset=" + str(tmp_total_low_offset) )
                        except Exception as e:
                            flog.info( inspect.stack()[0][3] + ": geen eerder record gevonden voor totaal waarden, 0 wordt gebruikt als waarde." )

                        ##############################################
                        # determine the totals for the found site ID #
                        # set the totals of high, low en both        #
                        ##############################################
                        solaredge_shared_lib.recalculate_totals( list_of_records,
                            total_high_offset=tmp_total_high_offset ,
                            total_low_offset=tmp_total_low_offset, 
                            flog=flog )

                        # delete records from list that are to old
                        delete_limited_date = ( datetime.datetime.strptime(end_date,"%Y-%m-%d") - datetime.timedelta(days=1096) ).strftime('%Y-%m-%d')

                        clean_list = list()
                        for rec in list_of_records:
                            if rec[0][0:10] < delete_limited_date:
                                continue
                            else:
                                clean_list.append ( rec )

                        list_of_records.clear() # give memory back

                        # make a string of SQL statements
                        sql_script = solaredge_shared_lib.generate_sql_text ( clean_list, flog )

                        #Bulk processing is about 40% faster then record for record.
                        try:
                            power_production_solar_db.executescript( sql_script )
                        except Exception as e:
                            flog.warning( inspect.stack()[0][3] + ": bulk update uur gefaald, record voor record worden verwerkt." + str(e.args[0]) )

                            idx = 0
                            while idx < len( clean_list ):
                                sql_script = solaredge_shared_lib.generate_sql_text ( clean_list, flog , first_idx=idx, last_idx=idx )
                                power_production_solar_db.executescript( sql_script )
                                idx += 1

                toc = time.perf_counter()
                flog.info( inspect.stack()[0][3] + ": " + str( len(clean_list) ) + " uur records verwerkt in " + f"{toc - tic:0.3f} seconden." )
            except Exception as e:
                flog.warning( inspect.stack()[0][3] + ": probleem met herladen data voor uur informatie " + str( site_id ) + " -> " + str(e.args[0]) )


            ######################################################
            # day processing                                     #
            ######################################################
            tic = time.perf_counter()
            list_of_records = list()
            max_timestamp   = '1970-01-01 00:00:00' # used to check that er no double records in the list 
            # limit range to dates that exceed the retention period.
            # delete_limited_date = ( datetime.strptime(end_date,"%Y-%m-%d") - datetime.timedelta(days=1096) ).strftime('%Y-%m-%d')
            try:

                list_of_sites   = solaredge_shared_lib.load_list_of_sites_from_config_db( db=config_db, flog=flog )
                date_list       = datetime_delta_lib.create_date_list( start_date, end_date, period = 'y', range=1, repeatdate=True )
                if not day_due:
                    date_list = []
                flog.debug( inspect.stack()[0][3] + ": date_list=" + str( date_list) )
                for date_set in date_list:

                    # start_date = "2016-10-25" #DEBUG om range fouten te testen
                    flog.debug( inspect.stack()[0][3] + ": start date=" + str( date_set[0]) + " stop date=" + str( date_set[1]) )

                    data = api.get_energy( 
                        api_query_list_of_ids,
                        date_set[0], 
                        date_set[1], 
                        time_unit=solaredge_lib.API_DAY #DIFF
                        )
                    rt_status_db.timestamp( 111, flog )

                    for idx in range( data['sitesEnergy']['count'] ):
    
                        #print ( "siteId[x] = ",  data['sitesEnergy']['siteEnergyList'][idx]['siteId'])
                        list_of_records.clear()

                        try:
                            site_id = data['sitesEnergy']['siteEnergyList'][idx]['siteId']
                            db_sql_index_number = solaredge_shared_lib.read_db_index_from_list( site_id, list_of_sites )
                            flog.info( inspect.stack()[0][3] + ": gestart met dag data voor site ID " + str( site_id ) +\
                                 " met DB index " +  str( db_sql_index_number ) + " voor periode " +  str(date_set[0]) + " - "  + str(date_set[1]))
                            data_set = data['sitesEnergy']['siteEnergyList'][idx ]['energyValues']['values']
                            #print ( "data_set = ", data_set )

                            for i in range( len(data_set) ):

                                kWh_value = data_set[i]['value']

                                if kWh_value == None:
                                    continue # there is no valid data for this timestamp.
                            
                                rec = solaredge_shared_lib.POWER_PRODUCTION_SOLAR_INDEX_REC

                                rec[0] = data_set[i]['date'][:10]+" 00:00:00" # TIMESTAMP
                                
                                #flog.info( str(rec) )
                                
                                if rec[0] <= max_timestamp:                                   # Make sure there is no double value in the list
                                    flog.debug( inspect.stack()[0][3] + " skipped timestamp  " + str( rec[0] ) + " all ready processed.")
                                    continue
                                max_timestamp = rec[0] 

                                rec[1] = db_sql_index_number + 3                              # TIMEPERIOD_ID 
                                rec[2] = 1                                                    # POWER_SOURCE_ID set to Solar Edge ID, default to 0.

                                #tariff_index = 0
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
                            flog.warning( inspect.stack()[0][3] + ": probleem met herladen data voor dag informatie " + str( site_id ) + " -> " + str(e.args[0]) )

                        ####################################################
                        # find previous total values from the SQL database #
                        ####################################################
                        tmp_total_high_offset = 0
                        tmp_total_low_offset  = 0
                        try:
                            start_date_from_api = str( list_of_records[0][0] ) # the oldest timestamp from the API
                            db_index_number_tmp = str( db_sql_index_number + 3 ) # DAY
                            
                            sql_timestamp = "select timestamp, PRODUCTION_KWH_HIGH_TOTAL, PRODUCTION_KWH_LOW_TOTAL from " +\
                                 const.DB_POWERPRODUCTION_SOLAR_TAB +\
                                 " where power_source_id=1 and TIMEPERIOD_ID=" + db_index_number_tmp +\
                                 " and timestamp == ( select max(timestamp) from " +\
                                 const.DB_POWERPRODUCTION_SOLAR_TAB + \
                                 " where power_source_id=1 and TIMEPERIOD_ID=" +\
                                 db_index_number_tmp + " and timestamp < '" + start_date_from_api + "')"
                            
                            #flog.debug( inspect.stack()[0][3] + ": sql = " + sql_timestamp )
                            record = power_production_solar_db.select_rec( sql_timestamp )
                            tmp_total_high_offset = float(record[0][1])
                            tmp_total_low_offset  = float(record[0][2])
                            flog.debug( inspect.stack()[0][3] + ": tmp_total_high_offset = " + str(tmp_total_high_offset) +\
                                                                 " tmp_total_low_offset=" + str(tmp_total_low_offset) )
                        except Exception as e:
                            flog.info( inspect.stack()[0][3] + ": geen eerder record gevonden voor totaal waarden, 0 wordt gebruikt als waarde." )

                        ##############################################
                        # determine the totals for the found site ID #
                        # set the totals of high, low en both        #
                        ##############################################
                        solaredge_shared_lib.recalculate_totals( list_of_records,
                            total_high_offset=tmp_total_high_offset ,
                            total_low_offset=tmp_total_low_offset, 
                            flog=flog )

                        # delete records from list that are to old
                        delete_limited_date = ( datetime.datetime.strptime(end_date,"%Y-%m-%d") - datetime.timedelta(days=1096) ).strftime('%Y-%m-%d')

                        clean_list = list()
                        for rec in list_of_records:
                            if rec[0][0:10] < delete_limited_date:
                                continue
                            else:
                                clean_list.append ( rec )

                        list_of_records.clear() # give memory back

                        # make a string of SQL statements
                        sql_script = solaredge_shared_lib.generate_sql_text ( clean_list, flog )

                        #Bulk processing is about 40% faster then record for record.
                        try:
                            power_production_solar_db.executescript( sql_script )
                        except Exception as e:
                            flog.warning( inspect.stack()[0][3] + ": bulk update dag gefaald, record voor record worden verwerkt." + str(e.args[0]) )

                            idx = 0
                            while idx < len( clean_list ):
                                sql_script = solaredge_shared_lib.generate_sql_text ( clean_list, flog , first_idx=idx, last_idx=idx )
                                power_production_solar_db.executescript( sql_script )
                                idx += 1

                toc = time.perf_counter()
                flog.info( inspect.stack()[0][3] + ": " + str( len(clean_list) ) + " dag records verwerkt in " + f"{toc - tic:0.3f} seconden." )
            except Exception as e:
                flog.warning( inspect.stack()[0][3] + ": probleem met herladen data voor dag informatie " + str( site_id ) + " -> " + str(e.args[0]) )


            ######################################################
            # month processing                                   #
            ######################################################
            tic = time.perf_counter()
            list_of_records = list()
            max_timestamp   = '1970-01-01 00:00:00' # used to check that er no double records in the list 
           
            try:

                list_of_sites   = solaredge_shared_lib.load_list_of_sites_from_config_db( db=config_db, flog=flog )

                date_list = []
                date_set  = []
                date_set.append ( ( datetime.datetime.now() - relativedelta( months=1 )).strftime('%Y-%m-01') )
                date_set.append ( end_date[0:7]+"-01" )
                date_list.append( date_set )
                if not full_poll:
                    date_list = []

                flog.debug( inspect.stack()[0][3] + ": date_list=" + str( date_list) )

                for date_set in date_list:

                    # start_date = "2016-10-25" #DEBUG om range fouten te testen
                    flog.debug( inspect.stack()[0][3] + ": start date=" + str( date_set[0]) + " stop date=" + str( date_set[1]) )

                    data = api.get_energy( 
                        api_query_list_of_ids,
                        date_set[0], 
                        date_set[1], 
                        time_unit=solaredge_lib.API_MONTH #DIFF
                        )
                    rt_status_db.timestamp( 111, flog )

                    for idx in range( data['sitesEnergy']['count'] ):
    
                        #print ( "siteId[x] = ",  data['sitesEnergy']['siteEnergyList'][idx]['siteId'])
                        list_of_records.clear()

                        try:
                            site_id = data['sitesEnergy']['siteEnergyList'][idx]['siteId']
                            db_sql_index_number = solaredge_shared_lib.read_db_index_from_list( site_id, list_of_sites )
                            flog.info( inspect.stack()[0][3] + ": gestart met maand data voor site ID " + str( site_id ) +\
                                 " met DB index " +  str( db_sql_index_number ) + " voor periode " +  str(date_set[0]) + " - "  + str(date_set[1]))
                            data_set = data['sitesEnergy']['siteEnergyList'][idx ]['energyValues']['values']
                            #print ( "data_set = ", data_set )

                            for i in range( len(data_set) ):

                                kWh_value = data_set[i]['value']

                                if kWh_value == None:
                                    continue # there is no valid data for this timestamp.
                            
                                rec = solaredge_shared_lib.POWER_PRODUCTION_SOLAR_INDEX_REC

                                rec[0] = data_set[i]['date'][:7]+"-01 00:00:00" # TIMESTAMP
                                
                                #flog.info( str(rec) )
                                
                                if rec[0] <= max_timestamp:                                   # Make sure there is no double value in the list
                                    flog.debug( inspect.stack()[0][3] + " skipped timestamp  " + str( rec[0] ) + " all ready processed.")
                                    continue
                                max_timestamp = rec[0] 

                                rec[1] = db_sql_index_number + 4                              # TIMEPERIOD_ID 
                                rec[2] = 1                                                    # POWER_SOURCE_ID set to Solar Edge ID, default to 0.

                                if tariff_index == 0:
                                    rec[3] = round(  ( kWh_value  / 1000 ), 3 ) # PRODUCTION_KWH_HIGH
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
                            flog.warning( inspect.stack()[0][3] + ": probleem met herladen data voor maand informatie " + str( site_id ) + " -> " + str(e.args[0]) )

                        ####################################################
                        # find previous total values from the SQL database #
                        ####################################################
                        tmp_total_high_offset = 0
                        tmp_total_low_offset  = 0
                        try:
                            start_date_from_api = str( list_of_records[0][0]   ) # the oldest timestamp from the API
                            db_index_number_tmp = str( db_sql_index_number + 4 ) # MONTH
                            
                            sql_timestamp = "select timestamp, PRODUCTION_KWH_HIGH_TOTAL, PRODUCTION_KWH_LOW_TOTAL from " +\
                                 const.DB_POWERPRODUCTION_SOLAR_TAB +\
                                 " where power_source_id=1 and TIMEPERIOD_ID=" + db_index_number_tmp +\
                                 " and timestamp == ( select max(timestamp) from " +\
                                 const.DB_POWERPRODUCTION_SOLAR_TAB + \
                                 " where power_source_id=1 and TIMEPERIOD_ID=" +\
                                 db_index_number_tmp + " and timestamp < '" + start_date_from_api + "')"
                            
                            #flog.debug( inspect.stack()[0][3] + ": sql = " + sql_timestamp )
                            record = power_production_solar_db.select_rec( sql_timestamp )
                            tmp_total_high_offset = float(record[0][1])
                            tmp_total_low_offset  = float(record[0][2])
                            flog.debug( inspect.stack()[0][3] + ": tmp_total_high_offset = " + str(tmp_total_high_offset) +\
                                                                 " tmp_total_low_offset=" + str(tmp_total_low_offset) )
                        except Exception as e:
                            flog.info( inspect.stack()[0][3] + ": geen eerder record gevonden voor totaal waarden, 0 wordt gebruikt als waarde." )

                        ##############################################
                        # determine the totals for the found site ID #
                        # set the totals of high, low en both        #
                        ##############################################
                        solaredge_shared_lib.recalculate_totals( list_of_records,
                            total_high_offset=tmp_total_high_offset ,
                            total_low_offset=tmp_total_low_offset, 
                            flog=flog )

                        # make a string of SQL statements
                        sql_script = solaredge_shared_lib.generate_sql_text ( list_of_records, flog) 

                        #Bulk processing is about 40% faster then record for record.
                        try:
                            power_production_solar_db.executescript( sql_script )
                        except Exception as e:
                            flog.warning( inspect.stack()[0][3] + ": bulk update maand gefaald, record voor record worden verwerkt." + str(e.args[0]) )

                            idx = 0
                            while idx < len( clean_list ):
                                sql_script = solaredge_shared_lib.generate_sql_text ( list_of_records, flog , first_idx=idx, last_idx=idx )
                                power_production_solar_db.executescript( sql_script )
                                idx += 1

                toc = time.perf_counter()
                flog.info( inspect.stack()[0][3] + ": " + str( len( list_of_records ) ) + " maand records verwerkt in " + f"{toc - tic:0.3f} seconden." )
            except Exception as e:
                flog.warning( inspect.stack()[0][3] + ": probleem met herladen data voor maand informatie " + str( site_id ) + " -> " + str(e.args[0]) )


            
            ######################################################
            # year processing                                    #
            ######################################################
            tic = time.perf_counter()
            list_of_records = list()
            max_timestamp   = '1970-01-01 00:00:00' # used to check that er no double records in the list 
           
            try:

                list_of_sites   = solaredge_shared_lib.load_list_of_sites_from_config_db( db=config_db, flog=flog )

                date_list = []
                date_set  = []
                date_set.append ( ( datetime.datetime.now() - relativedelta( years=1 )).strftime('%Y-01-01') )
                date_set.append ( end_date[0:4]+"-01-01" )
                date_list.append( date_set )
                if not full_poll:
                    date_list = []

                flog.debug( inspect.stack()[0][3] + ": date_list=" + str( date_list) )

                for date_set in date_list:

                    # start_date = "2016-10-25" #DEBUG om range fouten te testen
                    flog.debug( inspect.stack()[0][3] + ": start date=" + str( date_set[0]) + " stop date=" + str( date_set[1]) )

                    data = api.get_energy( 
                        api_query_list_of_ids,
                        date_set[0], 
                        date_set[1], 
                        time_unit=solaredge_lib.API_YEAR #DIFF
                        )
                    rt_status_db.timestamp( 111, flog )

                    for idx in range( data['sitesEnergy']['count'] ):
    
                        #print ( "siteId[x] = ",  data['sitesEnergy']['siteEnergyList'][idx]['siteId'])
                        list_of_records.clear()

                        try:
                            site_id = data['sitesEnergy']['siteEnergyList'][idx]['siteId']
                            db_sql_index_number = solaredge_shared_lib.read_db_index_from_list( site_id, list_of_sites )
                            flog.info( inspect.stack()[0][3] + ": gestart met jaar data voor site ID " + str( site_id ) +\
                                 " met DB index " +  str( db_sql_index_number ) + " voor periode " +  str(date_set[0]) + " - "  + str(date_set[1]))
                            data_set = data['sitesEnergy']['siteEnergyList'][idx ]['energyValues']['values']
                            #print ( "data_set = ", data_set )

                            for i in range( len(data_set) ):

                                kWh_value = data_set[i]['value']

                                if kWh_value == None:
                                    continue # there is no valid data for this timestamp.
                            
                                rec = solaredge_shared_lib.POWER_PRODUCTION_SOLAR_INDEX_REC

                                rec[0] = data_set[i]['date'][:4]+"-01-01 00:00:00" # TIMESTAMP
                                
                                #flog.info( str(rec) )
                                
                                if rec[0] <= max_timestamp:                                   # Make sure there is no double value in the list
                                    flog.debug( inspect.stack()[0][3] + " skipped timestamp  " + str( rec[0] ) + " all ready processed.")
                                    continue
                                max_timestamp = rec[0] 

                                rec[1] = db_sql_index_number + 5                              # TIMEPERIOD_ID 
                                rec[2] = 1                                                    # POWER_SOURCE_ID set to Solar Edge ID, default to 0.

                                if tariff_index == 0:
                                    rec[3] = round(  ( kWh_value  / 1000 ), 3 ) # PRODUCTION_KWH_HIGH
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
                            rt_status_db.timestamp( 112, flog )
                            flog.warning( inspect.stack()[0][3] + ": probleem met herladen data voor jaar informatie " + str( site_id ) + " -> " + str(e.args[0]) )

                        ####################################################
                        # find previous total values from the SQL database #
                        ####################################################
                        tmp_total_high_offset = 0
                        tmp_total_low_offset  = 0
                        try:
                            start_date_from_api = str( list_of_records[0][0]   ) # the oldest timestamp from the API
                            db_index_number_tmp = str( db_sql_index_number + 5 ) # YEAR
                            
                            sql_timestamp = "select timestamp, PRODUCTION_KWH_HIGH_TOTAL, PRODUCTION_KWH_LOW_TOTAL from " +\
                                 const.DB_POWERPRODUCTION_SOLAR_TAB +\
                                 " where power_source_id=1 and TIMEPERIOD_ID=" + db_index_number_tmp +\
                                 " and timestamp == ( select max(timestamp) from " +\
                                 const.DB_POWERPRODUCTION_SOLAR_TAB + \
                                 " where power_source_id=1 and TIMEPERIOD_ID=" +\
                                 db_index_number_tmp + " and timestamp < '" + start_date_from_api + "')"
                            
                            #flog.debug( inspect.stack()[0][3] + ": sql = " + sql_timestamp )
                            record = power_production_solar_db.select_rec( sql_timestamp )
                            tmp_total_high_offset = float(record[0][1])
                            tmp_total_low_offset  = float(record[0][2])
                            flog.debug( inspect.stack()[0][3] + ": tmp_total_high_offset = " + str(tmp_total_high_offset) +\
                                                                 " tmp_total_low_offset=" + str(tmp_total_low_offset) )
                        except Exception as e:
                            flog.info( inspect.stack()[0][3] + ": geen eerder record gevonden voor totaal waarden, 0 wordt gebruikt als waarde." )

                        ##############################################
                        # determine the totals for the found site ID #
                        # set the totals of high, low en both        #
                        ##############################################
                        solaredge_shared_lib.recalculate_totals( list_of_records,
                            total_high_offset=tmp_total_high_offset ,
                            total_low_offset=tmp_total_low_offset, 
                            flog=flog )

                        # make a string of SQL statements
                        sql_script = solaredge_shared_lib.generate_sql_text ( list_of_records, flog )

                        #Bulk processing is about 40% faster then record for record.
                        try:
                            power_production_solar_db.executescript( sql_script )
                        except Exception as e:
                            flog.warning( inspect.stack()[0][3] + ": bulk update jaar gefaald, record voor record worden verwerkt." + str(e.args[0]) )

                            idx = 0
                            while idx < len( clean_list ):
                                sql_script = solaredge_shared_lib.generate_sql_text ( list_of_records, flog , first_idx=idx, last_idx=idx )
                                power_production_solar_db.executescript( sql_script )
                                idx += 1

                toc = time.perf_counter()
                flog.info( inspect.stack()[0][3] + ": " + str( len( list_of_records ) ) + " jaar records verwerkt in " + f"{toc - tic:0.3f} seconden." )
            except Exception as e:
                flog.warning( inspect.stack()[0][3] + ": probleem met herladen data voor jaar informatie " + str( site_id ) + " -> " + str(e.args[0]) )
           
            # delete min, hour, day records passed the retention time.
            flog.info( inspect.stack()[0][3] + ": verouderde data wordt verwijderd." )
            
            #print ("list_of_sites ", list_of_sites )
            #flog.setLevel( logger.logging.DEBUG )
            solaredge_shared_lib.clean_db_by_retention(db=power_production_solar_db, flog=flog, site_list=list_of_sites )
            flog.info( inspect.stack()[0][3] + ": verouderde data is verwijderd." )
            #flog.setLevel( logger.logging.INFO )

            # after the poll, so the balance includes the credits it used.
            solaredge_shared_lib.save_credits( api, config_db, flog )
        #sys.exit()

        if time_out_in_seconds < LOOP_TIMEOUT_IN_SEC: # the timeout is initial set to zero (0) and now set to the normal loop time.
            time_out_in_seconds = LOOP_TIMEOUT_IN_SEC


###########################################################################
# get a list of site ID's from the metadata set                           #
###########################################################################
def get_site_ids( meta_data ):
    list_of_ids = list()
    for item in meta_data:
        list_of_ids.append( item['ID']) 
    return list_of_ids


###########################################################################
# get the smallest timestamp from the metadata set to yesterday           #
# if there is no metadata                                                 #
###########################################################################
def get_smalest_timestamp( meta_data ):

    yesterday = ( datetime.datetime.now() - datetime.timedelta(days=1)).strftime('%Y-%m-%d')

    for item in meta_data:
        if item['START_DATE'] < yesterday:
            timestamp = item['START_DATE']
    return yesterday


###########################################################################
# determine from the sql database what the newest date in the database is #
# to determine the timestamp range to get from the API.                   #
###########################################################################
def set_api_timestamps( meta_data ):
    for item in meta_data:
        #print ( item )
        try:
            sql_select = "select max(timestamp) from " + const.DB_POWERPRODUCTION_SOLAR_TAB +\
                    " where power_source_id=1 and TIMEPERIOD_ID = " + str( item['DB_INDEX']+1 ) #+1 is minutes
            record = power_production_solar_db.select_rec( sql_select )
            item['LAST_MINUTE_TS'] = None
            if record[0][0] != None:
                date = str( record[0][0] )[0:10]
                item['START_DATE'] = date
                item['LAST_MINUTE_TS'] = str( record[0][0] )
        except Exception as e:
            flog.error( inspect.stack()[0][3] + ": laatste SQL timestamp is niet te lezen." + str( e ) )
    
    return meta_data


##########################################################
# only read the active sites and return a list of active #
# sites with the attributes from the ENTRY dict.         #
##########################################################
def get_meta_site_data():

    ENTRY = {
        'START_DATE'                    : '',
        'DB_INDEX'                      : 0,
        "ID"                            : 0,
        'MAX_PRODUCTION_KWH_HIGH_TOTAL' : 0.0, 
        'MAX_PRODUCTION_KWH_LOW_TOTAL'  : 0.0,
        'MAX_PRODUCTION_KWH_TOTAL'      : 0.0,
        'MAX_DB_TIMESTAMP'              :'',
    }

    list_of_sites = solaredge_shared_lib.load_list_of_sites_from_config_db( db=config_db, flog=flog )

    api_query_set = list()

    for item in list_of_sites:
        try:
            try:
                # check if active else skip
                if item['SITE_ACTIVE'] == False:
                    flog.info( inspect.stack()[0][3] + ": site ID " + str( item['ID'] ) + " wordt niet verwerkt, site is niet actief." )
                    continue
                entry = ENTRY.copy()
                entry['START_DATE']         = item['START_DATE']
                entry['MAX_DB_TIMESTAMP']   = item['START_DATE']
                entry['DB_INDEX']           = item['DB_INDEX']
                entry['ID']                 = item['ID']
                api_query_set.append( entry )
            except Exception as e:
                flog.warning( inspect.stack()[0][3] + ": probleem met laden van site ID " + str( item['ID'] ) + " -> " + str(e.args[0]) )
        except Exception as e:
            flog.error( inspect.stack()[0][3] + ": herladen van sites mislukt gestopt -> " + str(e.args[0]) )

    # DEBUG add a second index for testing 
    #entry = ENTRY.copy()
    #entry['START_DATE'] = item['START_DATE']
    #entry['DB_INDEX']   = 30
    #entry['ID']         = item['ID']
    #api_query_set.append( entry )

    #set values from the database if there are any values.

    for item in api_query_set:

        try:
            sql_select = "select TIMESTAMP, PRODUCTION_KWH_HIGH_TOTAL, PRODUCTION_KWH_LOW_TOTAL from " + const.DB_POWERPRODUCTION_SOLAR_TAB +\
                " where power_source_id=1 and TIMEPERIOD_ID = " + str(item['DB_INDEX']+1) + \
                " and timestamp == ( select max(timestamp) from " + const.DB_POWERPRODUCTION_SOLAR_TAB + \
                " where power_source_id=1 and TIMEPERIOD_ID = " + str(item['DB_INDEX']+1) + ");"
            #print ( sql_select )
            record = power_production_solar_db.select_rec( sql_select )
            if record != []:
                item['MAX_DB_TIMESTAMP']                = str(record[0][0])
                item['MAX_PRODUCTION_KWH_HIGH_TOTAL']   =  record[0][1]
                item['MAX_PRODUCTION_KWH_LOW_TOTAL']    =  record[0][2]
                item['MAX_PRODUCTION_KWH_TOTAL']        =  record[0][1] + record[0][2]
        except Exception as e:
            flog.warning( inspect.stack()[0][3] + ": probleem met laden DB data -> " + str(e.args[0]) )


    return api_query_set


##########################################################
# replaces h,d,m or year records from minute datebase    #
##########################################################
def update_db( start_date, end_date ,base_period_id=20, period = 'h' ):

    flog.debug( inspect.stack()[0][3] + ": start_date=" + start_date + " end_date="  + end_date + " base_period_id=" + str(base_period_id) + " period=" + period)

    if period == 'h':
        base_period_id += 1
        substr_count = 14
        timestamp_suffix = ":00:00"
    elif period == 'd':
        substr_count = 11
        base_period_id += 2
        timestamp_suffix = " 00:00:00"
    elif period == 'm':
        substr_count = 8
        base_period_id += 3
        timestamp_suffix = "-01 00:00:00"
    elif period == 'y':
        substr_count = 5
        base_period_id += 4
        timestamp_suffix = "-01-01 00:00:00"

    try:
        #sql_script = solaredge_shared_lib.generate_sql_text ( list_of_records, flog )
        list_of_records = list()

        sql_select = "select distinct substr(TIMESTAMP,0," + str(substr_count) + ") from " +\
            const.DB_POWERPRODUCTION_SOLAR_TAB +\
            " where power_source_id=1 and TIMEPERIOD_ID = " + str(base_period_id) +\
            " and substr(TIMESTAMP,0," + str(substr_count) + ") >= '" + str(start_date)[0:substr_count-1] + "'"

        #flog.debug( inspect.stack()[0][3] + ": select SQL " + sql_select )

        records = power_production_solar_db.select_rec( sql_select )
        #print ( records )

        for timestamp in records:
            try:
                #print( timestamp[0] )
                sql_select = "select sum(production_kwh_high),sum(production_kwh_low), max(PRODUCTION_KWH_HIGH_TOTAL),\
                max(PRODUCTION_KWH_LOW_TOTAL), max(PRODUCTION_KWH_TOTAL) from powerproduction_solar\
                where power_source_id=1 and TIMEPERIOD_ID = " + str(base_period_id) + \
                " and substr(TIMESTAMP,0," + str(substr_count) + ") == '" + timestamp[0][0:substr_count-1] + "'"
                #print ( sql_select )

                record = power_production_solar_db.select_rec( sql_select )
                #print ( record )

                rec = solaredge_shared_lib.POWER_PRODUCTION_SOLAR_INDEX_REC
                rec[0] = str( timestamp[0] + timestamp_suffix  )
                rec[1] = str( base_period_id + 1 )
                rec[2] = 1
                rec[3] = record[0][0]
                rec[4] = record[0][1]
                rec[5] = record[0][2]
                rec[6] = record[0][3]
                rec[7] = record[0][4]
               
                list_of_records.append( rec.copy() )

            except Exception as e:
                flog.warning( inspect.stack()[0][3] + ": fout bij het inlezen van totaal waarde voor timestamp " + str(timestamp[0]) + " -> "+ str(e.args[0]) )


        #print("##", list_of_records )

        # Bulk processing is about 40% faster then record for record
        try:
            #raise Exception("TEST")
            # make a string of SQL statements
            sql_script = solaredge_shared_lib.generate_sql_text ( list_of_records, flog )
            #print ( "sql_script=", sql_script )
            power_production_solar_db.executescript( sql_script )
        except Exception as e:
            flog.warning( inspect.stack()[0][3] + ": bulk update gefaald, record voor record wordt verwerkt." + str(e.args[0]) )
            # use failsave if the bulk fails.
            idx = 0
            while idx < len( list_of_records ):
                sql_script = solaredge_shared_lib.generate_sql_text ( list_of_records, flog , first_idx=idx, last_idx=idx )
                power_production_solar_db.executescript( sql_script )
                idx += 1

    except Exception as e:
        flog.warning( inspect.stack()[0][3] + ": fout bij het inlezen van tijdspanne van records -> " + str(e.args[0]) )


########################################################
# check if the API key is changed and make an new API  #
# connection if necessary.                             #
########################################################
def check_and_set_api_key( apikey="", api=None ):

    # SolarEdge Monitoring API V2 credentials. The OAuth token file (homeowner,
    # Site Access) takes precedence over the Fleet Access API key from the config
    # database. The lib refreshes OAuth tokens itself and stores the rotated
    # refresh token in the OAuth file, so the object only needs to be created once.
    apikey_from_config = ""
    try:
        apikey_from_config = solaredge_shared_lib.read_api_key( config_db )
    except Exception as e:
        if not solaredge_lib.oauth_configured():
            flog.critical( inspect.stack()[0][3] + ": API key fout. melding: " + str(e.args[0]) )
            return apikey, api

    try:
        if api is None or apikey != apikey_from_config:
            apikey = apikey_from_config
            flog.debug( inspect.stack()[0][3] + ": solaredge V2 credentials zijn aangepast/ingesteld." )
            api = None
            api = solaredge_lib.Solaredge( apikey, debug=False ) # debug is for the solaredge lib only.
            rt_status_db.timestamp( 111, flog ) # last time a Solar Edge Api call was made 
    except Exception as e:
        rt_status_db.timestamp( 112, flog ) # last time a Solar Edge API call failed
        flog.critical( inspect.stack()[0][3] + ": API credentials fout. melding: " + str(e.args[0]) )
        api = None

    return apikey, api


########################################################
# close program when a signal is recieved.             #
########################################################
def saveExit(signum, frame):
    flog.info( inspect.stack()[0][3]+" SIGINT ontvangen, gestopt.")
    signal.signal( signal.SIGINT, original_sigint )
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
    signal.signal( signal.SIGINT, saveExit )
    Main(sys.argv[1:])
