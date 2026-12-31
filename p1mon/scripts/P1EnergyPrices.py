# run manual with ./P1EnergyPrices.py
import argparse
import const
import datetime
import filesystem_lib
import inspect
import logger
import os
import pwd
import pytz # type: ignore
import requests # type: ignore
import sqldb
import shutil
import sys
import signal
import sqldb_pricing
import time

prgname                 = 'P1EnergyPrices'

rt_status_db            = sqldb.rtStatusDb()
config_db               = sqldb.configDB()
price_db_electric_15min = sqldb_pricing.ElectricPricingDb()
price_db_electric_hour  = sqldb_pricing.ElectricPricingDb()

DB_DAYS_RETENTION           = 1096
LOOP_TIME_OUT_IN_SEC        = 60
AUTO_CLEAN_CYCLE_SEC        = 86400  # secs between updates 
PROVIDERS_UPDATE_CYCLE_SEC  = 86400  # secs between updates 

statistics = {
    'timestamp': '', 
    'yesterday': {
        'timestamp': '',
        'price_high': {
            'price_hour':       0,
            'time_hour':        '',
            'price_quarter':    0,
            'time_quarter':     '',
        },
        'price_low': {
            'price_hour':       0,
            'time_hour':        '',
            'price_quarter':    0,
            'time_quarter':     '',
        },
        'price_average': {
            'price_hour': 0,
            'price_quarter': 0 
        },
    },

    'today': {
            'timestamp': '',
            'price_high': {
                'price_hour':       0,
                'time_hour':        '',
                'price_quarter':    0,
                'time_quarter':     '',
            },
            'price_low': {
                'price_hour':       0,
                'time_hour':        '',
                'price_quarter':    0,
                'time_quarter':     '',
            },
            'price_average': {
                'price_hour': 0,
                'price_quarter': 0 
            },
            'price_current': { # only for today '
                'price_hour': 0,
                'price_quarter': 0 
            }
    },

    'tomorrow': {
        'timestamp': '',
        'price_high': {
            'price_hour':       0.1,
            'time_hour':        '',
            'price_quarter':    0.2,
            'time_quarter':     '',
        },
        'price_low': {
            'price_hour':       0.1,
            'time_hour':        '',
            'price_quarter':    0.2,
            'time_quarter':     '',
        },
        'price_average': {
            'price_hour': 0,
            'price_quarter': 0 
        },
    }
} 

def main(argv):

    auto_db_clean_counter    = AUTO_CLEAN_CYCLE_SEC # number of seconds between automatic data cleaning 
    providers_update_counter = PROVIDERS_UPDATE_CYCLE_SEC # update the list of providers when <= 0
    selected_energy_provider = ''
    
    my_pid = os.getpid()

    flog.info( "Start van programma met process id " + str(my_pid) )
    flog.info( inspect.stack()[0][3] + ": wordt uitgevoerd als user -> " + pwd.getpwuid( os.getuid() ).pw_name ) # type: ignore
    flog.info( inspect.stack()[0][3] + ": run cyclus is elke " + str(LOOP_TIME_OUT_IN_SEC) + " seconden." ) 

    parser = argparse.ArgumentParser(description='help informatie')
    parser = argparse.ArgumentParser(add_help=False) # suppress default UK help text

    parser.add_argument('-h', '--help', 
        action='help', default=argparse.SUPPRESS,
        help='Laat dit bericht zien en stop.')

    parser.add_argument('-l', '--loadkwhproviders',
        required=False,
        default=False,
        action="store_true",
        help="schrijf de lijst van kWh providers naar de config database." )
    
    parser.add_argument('-dor', '--deletedoldbrecords',
        required=False,
        default=False,
        action="store_true",
        help="verwijder database records die ouder zijn dan " + str( DB_DAYS_RETENTION ) + " dagen" )
    
    parser.add_argument('-dar', '--deletedallbrecords',
        required=False,
        default=False,
        action="store_true",
        help="verwijder all database records." )

    parser.add_argument('-f', '--forced',
        required=False,
        default=False,
        action="store_true",
        help="update de database ongeachte de aanwezig data.")

    parser.add_argument('-o', '--once',
        required=False,
        default=False,
        action="store_true",
        help="doorloop de loop eenmaal, handig als in deze met --forced wordt gebruikt om database te updaten.")

    args = parser.parse_args()

    ###################################
    # init stuff                      #
    ###################################

    copy_db_files(mode="2ram", forced=False)

    # 15 min table
    try:
        price_db_electric_15min.init( const.FILE_DB_ENERGY_PRICES , const.DB_ELECTRIC_PRICES_15MIN_TAB )
        price_db_electric_15min.defrag()
        price_db_electric_15min.integrity_check()
    except Exception as e:
        flog.critical(inspect.stack()[0][3]+": Database niet te openen(1)." + const.FILE_DB_ENERGY_PRICES + ") melding:" + str(e.args[0]))
        sys.exit(1)
    flog.info( inspect.stack()[0][3] + ": database tabel " + const.DB_ELECTRIC_PRICES_15MIN_TAB + " succesvol geopend.")

    # hour table
    try:
        price_db_electric_hour.init( const.FILE_DB_ENERGY_PRICES , const.DB_ELECTRIC_PRICES_HOUR_TAB  )
        price_db_electric_hour.defrag()
        price_db_electric_hour.integrity_check()
    except Exception as e:
        flog.critical(inspect.stack()[0][3]+": Database niet te openen(2)." + const.FILE_DB_ENERGY_PRICES + ") melding:" + str(e.args[0]))
        sys.exit(1)
    flog.info( inspect.stack()[0][3] + ": database tabel " + const.DB_ELECTRIC_PRICES_HOUR_TAB  + " succesvol geopend.")

    # open van status database
    try:    
        rt_status_db.init( const.FILE_DB_STATUS,const.DB_STATUS_TAB )
    except Exception as e:
        flog.critical(inspect.stack()[0][3]+": Database niet te openen(3)." + const.FILE_DB_STATUS + ") melding:" + str(e.args[0]) )
        sys.exit(1)
    flog.debug( inspect.stack()[0][3] + ": database tabel " + const.FILE_DB_STATUS + " succesvol geopend.")
    

    # open van config database
    try:
        config_db.init( const.FILE_DB_CONFIG,const.DB_CONFIG_TAB )
    except Exception as e:
        flog.critical( inspect.stack()[0][3]+": database niet te openen(4)."+const.FILE_DB_CONFIG + ") melding:" + str(e.args[0]) )
        sys.exit(1)
    flog.info(inspect.stack()[0][3]+": database tabel " + const.DB_CONFIG_TAB + " succesvol geopend." )


    #######################################
    # processing args                     #
    #######################################
    if args.deletedallbrecords == True:
        if clean_database(mode="all") == True:
            flog.info( inspect.stack()[0][3] + ": alle database records zijn verwijderd." )
            sys.exit(0)
        else:
            flog.error( inspect.stack()[0][3] + ": problemen met het verwijderen van alle database records." )
            sys.exit(1)

    if args.deletedoldbrecords == True:
        if clean_database() == True:
            flog.info( inspect.stack()[0][3] + ": database records die ouder zijn dan " + str( DB_DAYS_RETENTION ) + " dagen verwijderd." )
            sys.exit(0)
        else:
            flog.error( inspect.stack()[0][3] + ": problemen met het verwijderen van oude database records." )
            sys.exit(1)
        

    if args.loadkwhproviders == True:
        if update_providers_in_database() == True:
            flog.info( inspect.stack()[0][3] + ": lijst van kWh providers is aangepast." )
            sys.exit(0)
        else: 
            flog.error( inspect.stack()[0][3] + ": lijst van kWh providers is niet aan te passen." )
            sys.exit(1)

    #flog.info( inspect.stack()[0][3] + ": gestopt zonder iets uit te voeren." )
    #sys.exit(0)
    

    # set proces gestart timestamp
    rt_status_db.timestamp( 140, flog )

    ###################################################
    # is a continues running process                  #
    # this is run when no options are supplied        #
    ###################################################
    while True:

        # set this flag as the database is changed
        # to trigger a copy to disk
        database_update_is_done = False
        time_now = datetime.datetime.now() # current datetime

        # read from the config database the user selected energy provider
        tmp = selected_energy_provider 
        _id, selected_energy_provider, _label = config_db.strget(236, flog) # type: ignore
        if tmp != selected_energy_provider:
            flog.info( inspect.stack()[0][3] + ": energy provider in the database is ingesteld op: "+ str(selected_energy_provider) )
            args.forced = True # force a reread of the prices
            tmp = selected_energy_provider # reset
        flog.debug( inspect.stack()[0][3] + ": energy provider in the database : " + str(selected_energy_provider) )
        
        ################################################
        # update the kWh providers periodically        #
        ################################################
        if providers_update_counter <= 0 or args.forced == True:
            update_providers_in_database()
            providers_update_counter = PROVIDERS_UPDATE_CYCLE_SEC

        #############################################################################
        # electric energy update database                                           #
        # rules:                                                                    #
        # if today and tomorrow have data do nothing                                #
        # if today does not have data update                                        #
        # if tomorrow has no data and it between 15:00 - 23:59 get data             #
        # if forced is om update anyway                                             #
        # we only check 15 min data and not the hour data. when 15 min. data needs  #
        # an update we also update the hour values                                  #
        #############################################################################
        update_flag = data_exist_in_db() # return 0: no data/failure on db, 1:today only, 2:tomorrow  3:today and tomorrow 
        #print ( update_flag ) 
        if update_flag != 3 or args.forced == True: # something to do 
            flog.debug( inspect.stack()[0][3] + " database update gestart." )
            if update_flag == 0 or args.forced == True:
                flog.debug( inspect.stack()[0][3] + " database update gestart voor vandaag en morgen" )
                database_update_is_done = update_prices_in_database( energy_provider = selected_energy_provider, interval='quarterly') 
                database_update_is_done = update_prices_in_database( energy_provider = selected_energy_provider, interval='hourly') 
            elif update_flag == 1 or args.forced == True:
                time_now = datetime.datetime.now() # current date time
                if int(time_now.strftime("%H")) > 14 or args.forced == True: # time of day two o'clock. only update the tomorrow on the most likely time. 
                    flog.debug( inspect.stack()[0][3] + " database update gestart voor morgen." )
                    database_update_is_done = update_prices_in_database( energy_provider = selected_energy_provider, interval='quarterly')
                    database_update_is_done = update_prices_in_database( energy_provider = selected_energy_provider, interval='hourly') 

            if  database_update_is_done == True:
                rt_status_db.timestamp( 141, flog )
                flog.debug( inspect.stack()[0][3] + " database is aangepast met laatste data." )
        else:
            flog.debug( inspect.stack()[0][3] + " database update niet nodig." )

        ################################################
        # periodic cleaning of database of old records #
        ################################################
        flog.debug( inspect.stack()[0][3] + " auto_db_clean_counter is " + str(auto_db_clean_counter) + " secs." )
        if auto_db_clean_counter <= 0: 
            flog.info( inspect.stack()[0][3] + " periodieke verwijdering van oude records gestart." )
            clean_database(mode="old")
            auto_db_clean_counter = AUTO_CLEAN_CYCLE_SEC

        
        ##################################################
        # ram naar diskcopy als er een update is geweest #
        # van de database.                               #
        ##################################################
        if database_update_is_done:
            database_update_is_done = False # reset the copy flag
            copy_db_files(mode="2disk", forced=True)

        ##################################################
        # update statistics every 30 minutes and when    #
        # the hour changes                               # 
        ##################################################
        #flog.setLevel( logger.logging.DEBUG )
        statistics_sql_query(day="yesterday")
        statistics_sql_query(day="today")
        statistics_sql_query(day="tomorrow")
        json_save_text = str(statistics).replace("'", '"').strip()
        #print ( json_save_text )
        rt_status_db.strset( json_save_text, 142, flog) # write json with stat data to config database.
        #flog.setLevel( logger.logging.INFO )
        
        #############################################
        # update cycle counters                     #
        #############################################
        auto_db_clean_counter = auto_db_clean_counter - LOOP_TIME_OUT_IN_SEC
        providers_update_counter =  providers_update_counter - LOOP_TIME_OUT_IN_SEC

        if args.once == True:
            flog.info( inspect.stack()[0][3] + " gestopt na 1 verwerkingscyclus." ) 
            sys.exit(0)

        if args.forced == True:
            args.forced = False # rest after one complete loop.

        flog.debug( inspect.stack()[0][3] + " loop run " + str(LOOP_TIME_OUT_IN_SEC) + " secs." )
        time.sleep( LOOP_TIME_OUT_IN_SEC ) 



#############################################
# support routine to proces the sql         #
# ########################################### 
def statistics_sql_query(day="today"):

    time_now = datetime.datetime.now() # current datetime

    if (day == "today"):
        timestamp_str = time_now.strftime("%Y-%m-%d")
        time = time_now # needed for statistics timestamp
        flog.debug(inspect.stack()[0][3]+": day today" )
    elif (day == 'tomorrow'):
        flog.debug(inspect.stack()[0][3]+": day tomorrow" )
        time = time_now + datetime.timedelta(days=1)
        timestamp_str = time.strftime("%Y-%m-%d")
    elif (day == 'yesterday'):
        flog.debug(inspect.stack()[0][3]+": day yesterday" )
        time = time_now + datetime.timedelta(days=-1)
        timestamp_str = time.strftime("%Y-%m-%d")

    try:

        # reset values for the next run in the case there is no
        # database data. 
        statistics['timestamp'] = time_now.strftime("%Y-%m-%d %H:%M:%S")
        statistics[day]['price_high']['time_hour']  = ''
        statistics[day]['price_high']['price_hour'] = 0 
        statistics[day]['price_high']['time_quarter']  = ''
        statistics[day]['price_high']['price_quarter'] = 0
        statistics[day]['price_low']['time_hour']  = ''
        statistics[day]['price_low']['price_hour'] = 0
        statistics[day]['price_low']['time_quarter']  = ''
        statistics[day]['price_low']['price_quarter'] = 0
        statistics[day]['price_average']['price_hour']  = 0
        statistics[day]['price_average']['price_quarter']  = 0
      
        # set day timestamp
        statistics[day]['timestamp'] = timestamp_str #time.strftime("%Y-%m-%d %H:%M:%S")

        if (day == "today"):
            statistics['today']['price_current']['price_hour']  = 0
            statistics['today']['price_current']['price_quarter'] = 0

        # HIGH 
        sqlstr = "select timestamp, price_kwh_total from " + const.DB_ELECTRIC_PRICES_HOUR_TAB + " as x where x.PRICE_KWH_TOTAL = ( select max( PRICE_KWH_TOTAL ) from " + const.DB_ELECTRIC_PRICES_HOUR_TAB + " where substr(timestamp,1,10) = '" + timestamp_str + "');" 
        flog.debug(inspect.stack()[0][3]+": sql electric query  = " + sqlstr )
        rec = price_db_electric_hour.select_rec( sqlstr )
        if len(rec) >0 :
            statistics[day]['price_high']['time_hour']  = timestring_range( rec[0][0] , 'hour' )
            statistics[day]['price_high']['price_hour'] = rec[0][1] 

            
        sqlstr = "select timestamp, price_kwh_total from " + const.DB_ELECTRIC_PRICES_15MIN_TAB + " as x where x.PRICE_KWH_TOTAL = ( select max( PRICE_KWH_TOTAL ) from " + const.DB_ELECTRIC_PRICES_15MIN_TAB + " where substr(timestamp,1,10) = '" + timestamp_str + "');" 
        flog.debug(inspect.stack()[0][3]+": sql electric query = " + sqlstr )
        rec = price_db_electric_15min.select_rec( sqlstr )
        if len(rec) >0:
            statistics[day]['price_high']['time_quarter']  = timestring_range( rec[0][0] , '15min' )
            statistics[day]['price_high']['price_quarter'] = rec[0][1]  

        #low 
        sqlstr = "select timestamp, price_kwh_total from " + const.DB_ELECTRIC_PRICES_HOUR_TAB + " as x where x.PRICE_KWH_TOTAL = ( select min( PRICE_KWH_TOTAL ) from " + const.DB_ELECTRIC_PRICES_HOUR_TAB + " where substr(timestamp,1,10) = '" + timestamp_str + "');" 
        flog.debug(inspect.stack()[0][3]+": sql electric query  = " + sqlstr )
        rec = price_db_electric_hour.select_rec( sqlstr )
        if len(rec) >0:
            statistics[day]['price_low']['time_hour']  = timestring_range( rec[0][0] , 'hour' )
            statistics[day]['price_low']['price_hour'] = rec[0][1] 
        
        sqlstr = "select timestamp, price_kwh_total from " + const.DB_ELECTRIC_PRICES_15MIN_TAB + " as x where x.PRICE_KWH_TOTAL = ( select min( PRICE_KWH_TOTAL ) from " + const.DB_ELECTRIC_PRICES_15MIN_TAB + " where substr(timestamp,1,10) = '" + timestamp_str + "');" 
        flog.debug(inspect.stack()[0][3]+": sql electric query = " + sqlstr )
        rec = price_db_electric_15min.select_rec( sqlstr )
        if len(rec) >0:
            statistics[day]['price_low']['time_quarter']  = timestring_range( rec[0][0] , '15min' )
            statistics[day]['price_low']['price_quarter'] = rec[0][1]  

        # avg 
        sqlstr = " select avg( PRICE_KWH_TOTAL ) from " + const.DB_ELECTRIC_PRICES_HOUR_TAB + " where substr(timestamp,1,10) = '" + timestamp_str +"';"
        flog.debug(inspect.stack()[0][3]+": sql electric query  = " + sqlstr )
        rec = price_db_electric_hour.select_rec( sqlstr )
        
        if len(rec) >0 and rec[0][0] != None:
            statistics[day]['price_average']['price_hour']  = rec[0][0]

        sqlstr = " select avg( PRICE_KWH_TOTAL ) from " + const.DB_ELECTRIC_PRICES_15MIN_TAB + " where substr(timestamp,1,10) = '" + timestamp_str +"';"
        flog.debug(inspect.stack()[0][3]+": sql electric query  = " + sqlstr )
        rec = price_db_electric_15min.select_rec( sqlstr )
        if len(rec) >0 and rec[0][0] != None:
            statistics[day]['price_average']['price_quarter'] = rec[0][0]

        if ( day == "today"):
            time_today_hour = time_now.strftime("%Y-%m-%d %H")
            time_today_minute =  int(time_now.strftime("%M"))

            if (time_today_minute >= 0 and time_today_minute <15 ):
                normalized_minute = ":00" 
            elif (time_today_minute >= 15 and time_today_minute <30):
                normalized_minute = ":15" 
            elif (time_today_minute >= 30 and time_today_minute <45 ): 
                normalized_minute = ":30"
            else:
                normalized_minute = ":45"

            # current price (only for today )
            sqlstr = " select timestamp, price_kwh_total from " + const.DB_ELECTRIC_PRICES_HOUR_TAB + " where substr(timestamp,1,13) = '" + time_today_hour + "';"
            flog.debug(inspect.stack()[0][3]+": sql electric query = " + sqlstr )
            rec = price_db_electric_hour.select_rec( sqlstr )
            if len(rec) >0:
                statistics['today']['price_current']['price_hour']  = rec[0][1]
    
            sqlstr = " select timestamp, price_kwh_total from " + const.DB_ELECTRIC_PRICES_15MIN_TAB + " where substr(timestamp,1,16) = '" + time_today_hour + normalized_minute + "';"
            flog.debug(inspect.stack()[0][3]+": sql electric query = " + sqlstr )
            rec = price_db_electric_15min.select_rec( sqlstr )
            if len(rec) >0:
                statistics['today']['price_current']['price_quarter'] = rec[0][1]
            
    except Exception as e:
        flog.warning( inspect.stack()[0][3] + ": melding: " + str(e) ) 

#####################################################################
# make a string with a from and to date hour or quarter             #
#####################################################################
def timestring_range(timestr, mode="15min"): 


    time_in = datetime.datetime.strptime( timestr, "%Y-%m-%d %H:%M:%S")
    
    if mode == 'hour':
        time_next = time_in + datetime.timedelta(hours=1)
        return time_in.strftime("%H:00") + " - " + time_next.strftime("%H:00")

    if mode == '15min':
        
        #print ( "time_in.minute = ", time_in.minute )

        if (time_in.minute >= 0 and time_in.minute <15 ):
            normalized_minute = "00"
        elif (time_in.minute >= 15 and time_in.minute <30):
            normalized_minute = "15"
        elif (time_in.minute >= 30 and time_in.minute <45 ): 
            normalized_minute = "30"
        else:
            normalized_minute = "45"
        #print ( " normalized_minute = ",  normalized_minute )

        normalized_time_in = timestr[0:14] + normalized_minute + timestr[16:]
        #print ( "normalized_time_in = ", normalized_time_in)
        time_start = datetime.datetime.strptime( normalized_time_in, "%Y-%m-%d %H:%M:%S")
        time_next = time_in + datetime.timedelta(minutes=15)

        return time_start.strftime("%H:%M") + " - " + time_next.strftime("%H:%M")

        

#####################################################################
# checks the database if DB has the records for today or tomorrow   #
# return 0: no data or on failure to read the database              #
# 1:today only, 2: tomorrow 3:today and tomorrow                    #
#####################################################################
def data_exist_in_db(): 

    time_now = datetime.datetime.now() # current datetime
    today = time_now.strftime("%Y-%m-%d")
    time_tomorrow = time_now + datetime.timedelta(days=1)
    tomorrow = time_tomorrow.strftime("%Y-%m-%d")
    r = 0 # ) no data in database

    sqlstr = "select count(*) FROM " + const.DB_ELECTRIC_PRICES_15MIN_TAB + " where substr(timestamp,1,10) = '"  + str(today) + "';"
    flog.debug(inspect.stack()[0][3]+": sql electric query vandaag = " + sqlstr )

    try:
        rec = price_db_electric_15min.select_rec( sqlstr )
        flog.debug( inspect.stack()[0][3] + ": aantal records gevonden in " + const.DB_ELECTRIC_PRICES_15MIN_TAB + " op " +  str(today) + " = "  + str(rec[0][0])) 
        if int(rec[0][0]) > 10:
            r = r + 1
    except Exception as e:
        flog.warning( inspect.stack()[0][3] + ": sql: " + sqlstr + " melding: "+ str(e) ) 


    sqlstr = "select count(*) FROM " + const.DB_ELECTRIC_PRICES_15MIN_TAB + " where substr(timestamp,1,10) = '"  + str(tomorrow) + "';"
    flog.debug(inspect.stack()[0][3]+": sql electric query tomorrow = " + sqlstr )
    
    try:
        rec = price_db_electric_15min.select_rec( sqlstr )
        flog.debug( inspect.stack()[0][3] + ": aantal records gevonden in " + const.DB_ELECTRIC_PRICES_15MIN_TAB + " op " +  str(tomorrow) + " = "  + str(rec[0][0])) 
        if int(rec[0][0]) > 10:
                r = r + 2

    except Exception as e:
        flog.warning( inspect.stack()[0][3] + ": sql: " + sqlstr + " melding: "+ str(e) ) 

    return r 

#####################################################################
# update the database is the json is ok                             #
# r=false no update                                                 #
#####################################################################
def update_prices_in_database(energy_provider="unknown", interval='quarterly'): 

    r = 0 
    try:
  
        json_data = get_data_from_api(mode="prices", interval=interval)

        if json_data != None:

            if 'energy_tax' in json_data:
                energy_tax = json_data["energy_tax"]
            else:
                energy_tax = 0
                flog.warning(inspect.stack()[0][3]+": probleem met laden van energiebelasting kosten via de API (energy_tax)." )

            if 'provider_charge'in json_data:
                provider_charge = json_data["provider_charge"]
            else:
                provider_charge = 0
                flog.warning(inspect.stack()[0][3]+": probleem met laden van provider kosten via de API (provider_charge)." )

            if 'today'in json_data:
                entries = json_data["today"]
                for entry in entries:
                    #print ( to_local_timestamp(entry["t"]),  entry["price"],  energy_tax, provider_charge )
                    process_electric_db_record( timestamp=to_local_timestamp(entry["t"]) ,price=entry["price"], energy_tax=energy_tax, provider_charge=provider_charge, energy_provider=energy_provider, interval=interval )
                r = True

            if 'tomorrow' in json_data:
                entries = json_data["tomorrow"]
                #print("# entries", entries )
                if entries != None:
                    for entry in entries:
                        process_electric_db_record( timestamp=to_local_timestamp(entry["t"]) ,price=entry["price"], energy_tax=energy_tax, provider_charge=provider_charge, energy_provider=energy_provider,  interval=interval)
                    r = True
                
    except Exception as e:
        flog.warning(inspect.stack()[0][3]+": probleem met laden van de prijzen in de database. melding = " + str(e.args[0]) )
        r = False

    return r 
  
#########################################################
# process electric record                               #
#########################################################
def process_electric_db_record(timestamp, price, energy_tax, provider_charge, energy_provider, interval):

        table = "onbekend" 

        if interval == "quarterly":
            table = const.DB_ELECTRIC_PRICES_15MIN_TAB  
        if interval == 'hourly':
            table = const.DB_ELECTRIC_PRICES_HOUR_TAB
    
        try:
            sqlstr = "replace into " + str(table) + " (TIMESTAMP, PRICE_KWH_TOTAL, PRICE_KWH_ENERGY_TAX, PRICE_KWH_PROVIDER_CHARGE, PROVIDER_ID ) values ('" + \
            str( timestamp )  + "'," +\
            str( price ) + "," +\
            str( energy_tax ) + "," + \
            str( provider_charge ) + ",'" + \
            str( energy_provider ) + "'" \
            ");"
            sqlstr=" ".join(sqlstr.split())
            price_db_electric_15min.execute( sqlstr )
            #flog.debug(inspect.stack()[0][3]+": sql electric = " + sqlstr )
        except Exception as e:
            flog.warning( inspect.stack()[0][3] + ": sql: " + sqlstr + " melding: "+ str(e) )

################################################################
# write the json formatted data to the config DB               # 
# structure is id the url part en name the human readable part #                             
# {"id": "coolblue-energie", "name": "Coolblue Energie"}       #
# used in the web UI to set the ID part                        #
# return: true on succes, or else false                        #
################################################################
def update_providers_in_database(): 

    try:
  
        json_data = get_data_from_api(mode="providers")
        if json_data != None:
            entries = json_data["providers"]
        else:
            raise Exception("Geen data terug gekregen van de API." ) 
        sql_save_text = str(entries).replace("'", '"')
        config_db.strset(  sql_save_text, 235, flog) # write json to config database.
        #flog.debug( inspect.stack()[0][3] + " database gevuld met providers json -> " + str(sql_save_text) )
        return True
    
    except Exception as e:
        flog.warning(inspect.stack()[0][3]+": probleem met het lezen van providers. melding = " + str(e.args[0]) )

    return False

##################################################
# API provided by https://epexprijzen.nl/        #
# returns data in json format                    #
# mode =  prices OR providers                    #
# for mode prices the parameters interval and    #
# provider must be provided                      #
# interval quarterly OR hourly                   #
# provider name of the supplier of energy, use   #
# the providers mode to find a list of providers #
# returns None or Json data                      #
##################################################
def get_data_from_api(mode="prices" , interval="quarterly", provider="anwb-energie" ): 

    try:
    
        headers = {
            'user-agent': 'P1-monitor '+ const.P1_VERSIE 
            }
    
        if mode == "prices":
            url = 'https://epexprijzen.nl/api/v1/prices/' + str(provider) + "/" + str(interval)
        if mode == "providers":
            url = 'https://epexprijzen.nl/api/v1/providers'

        r = requests.get(url , headers=headers, timeout=5)

        flog.debug(inspect.stack()[0][3]+": api url " + str(url) )

        if r.status_code != requests.codes.ok:
            flog.critical(inspect.stack()[0][3]+": www.dynamisch-tarief melding: " + str(r.status_code) )
            return None
        else:
            flog.debug(inspect.stack()[0][3]+": api query succesvol: " + str(r.url) )
            return r.json()
            
    except Exception as e:
        flog.error(inspect.stack()[0][3]+": request voor api call " + url + " melding = " + str(e.args[0]) )
        return None

#################################################
# copy files from or to disk                    #
# mode = 2disk (ram to disk)                    #
# mode = 2ram (disk to ram )                    #
# force: when this is set the copy will be made #
# if not set then check is done if the file     #
# exists, if it exist no copy will be done      #
# return true is ok, false is an error occurred #
#################################################
def copy_db_files(mode="2disk", forced=False):

    if mode == "2disk":
        try:

            source = const.FILE_DB_ENERGY_PRICES
            destination = const.DIR_FILEDISK
            #print( source , destination )

            if os.path.isfile(const.FILE_DB_ENERGY_PRICES) and forced == False: # already exist skip unless forced is active
                flog.debug(inspect.stack()[0][3]+": copy ram to disk skipped file exist " )
                return
            
            #shutil.copy2( source , destination ) 
            flog.debug(inspect.stack()[0][3]+": copy ram to disk done" )
        except Exception as e: 
            flog.error(inspect.stack()[0][3]+": database copy naar disk gefaald.  melding = " + str(e.args[0]) )
         
    if mode == "2ram":  
        try:
            source = const.DIR_FILEDISK + const.DB_ENERGY_PRICES + ".db"
            destination = const.DIR_RAMDISK
            #print( source , destination )

            if os.path.isfile(const.FILE_DB_ENERGY_PRICES) and forced == False: # already exist skip unless forced is active
                flog.debug(inspect.stack()[0][3]+": copy disk to ram skipped file exist " )
                return
            
            shutil.copy2( source , destination ) 
            flog.debug(inspect.stack()[0][3]+": copy disk to ram done" )
        except Exception as e: 
            flog.error(inspect.stack()[0][3]+": database copy naar ram gefaald.  melding = " + str(e.args[0]) )

#################################################
# remove entries from the database              #
# mode = older then the retention time          #
# mode = all remove all records.                #
# return true is ok, false is an error occurred #
#################################################
def clean_database(mode="old"):

    time_now = datetime.datetime.now() # current datetime
    end_time = time_now - datetime.timedelta(days=DB_DAYS_RETENTION) # datetime after 10 days
    date_time_str = end_time.strftime("%Y-%m-%d %H:%M:%S")

    if mode == "old":
        sql_del_str_e_15min = "delete from " + const.DB_ELECTRIC_PRICES_15MIN_TAB + " where timestamp < '" + date_time_str + "'"
        sql_del_str_e_hour  = "delete from " + const.DB_ELECTRIC_PRICES_HOUR_TAB + " where timestamp < '" + date_time_str + "'"
    if mode == "all":
        sql_del_str_e_15min = "delete from " + const.DB_ELECTRIC_PRICES_15MIN_TAB
        sql_del_str_e_hour = "delete from " + const.DB_ELECTRIC_PRICES_HOUR_TAB
       
    sql_del_str_e_15min_compressed = " ".join(sql_del_str_e_15min.split())
    sql_del_str_e_hour_compressed = " ".join(sql_del_str_e_hour.split())
   
    try:
        flog.debug(inspect.stack()[0][3]+": sql delete = " + sql_del_str_e_15min_compressed )
        price_db_electric_15min.execute( sql_del_str_e_15min_compressed )
        flog.debug(inspect.stack()[0][3]+": sql delete = " + sql_del_str_e_hour_compressed )
        price_db_electric_15min.execute( sql_del_str_e_hour_compressed )
    except Exception as e:
        flog.error(inspect.stack()[0][3]+": verwijderen van kwh prijs records gefaald. Melding = " + str(e.args[0]) )
        return False
    
    return True

################################################
# convert UTC to localtime                     #
################################################
def to_local_timestamp(utc_time):
     local_timezone  = pytz.timezone('Europe/Amsterdam')
     try:
        timestamp_obj = datetime.datetime.strptime(utc_time,"%Y-%m-%dT%H:%M:%S%z")
        local_datetime = timestamp_obj.replace(tzinfo=pytz.utc)
        local_datetime = local_datetime.astimezone(local_timezone).strftime("%Y-%m-%d %H:%M:%S")
        return local_datetime
     except Exception as e:
        flog.error( inspect.stack()[0][3] + ": conversie mislukt fout melding: "+ str(e) )
        return utc_time

########################################################
# reset signals and close stuff                        #
########################################################
def saveExit(signum, frame):
    signal.signal(signal.SIGINT, original_sigint)
    print("SIGINT ontvangen, gestopt.")
    sys.exit(0)

########################################################
# init                                                 #
########################################################
if __name__ == "__main__":
    try:
        os.umask( 0o002 )
        filepath = const.DIR_FILELOG + prgname + ".log"
        try:
            filesystem_lib.set_file_permissions( filepath=filepath, permissions='664' ) # type: ignore
            filesystem_lib.set_file_owners( filepath=filepath, owner_group='p1mon:p1mon' ) # type: ignore
        except:
            pass # don nothing as when this fails, it still could work

        flog = logger.fileLogger( const.DIR_FILELOG + prgname + ".log" , prgname) 
        flog.setLevel( logger.logging.INFO )
        flog.consoleOutputOn( True )
    except Exception as e:
        print ("critical geen logging mogelijke, gestopt.:" + str(e.args[0]))
        sys.exit(1)

    original_sigint = signal.getsignal(signal.SIGINT)
    signal.signal(signal.SIGINT, saveExit)
    main(sys.argv[1:])
