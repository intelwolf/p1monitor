#!/usr/bin/env python3
####################################################################
# P1GasRepair.py                                                   #
#                                                                  #
# Repairs the gas values in the P1 Monitor history database that   #
# were damaged by the updateGas() bug in P1Db.py (v4.0.0.0):       #
#                                                                  #
#  1. A day with more than 10 m3 gas was seen as an error. The     #
#     start value of that day was overwritten and the daily gas    #
#     value was reset to nearly zero for the rest of the day.      #
#  2. A gas reading of 0 (missing value) gave a zero day value and #
#     a huge spike (the whole meter reading) in the hour graph.    #
#                                                                  #
# The gas METER READINGS stored in the hour and day tables were    #
# not damaged, so the consumption can be calculated again from     #
# them, for the full history. Repaired are:                        #
#   day    VERBR_GAS_X = reading(day) - reading(day before)        #
#   hour   VERBR_GAS_X = reading(hour) - reading(hour before)      #
#   month  VERBR_GAS_X = sum of the days of that month             #
#   year   VERBR_GAS_X = sum of the months of that year            #
#   minute the overwritten start record of a day (last 31 days)    #
# Today is never changed, P1Db calculates that one itself.         #
#                                                                  #
# Usage (the database in the ramdisk is the live one):             #
#   ./P1GasRepair.py                    show what would change     #
#   ./P1GasRepair.py --apply            backup and repair          #
#   ./P1GasRepair.py --apply --from 2025-11-01 --to 2026-02-28     #
# Afterwards write the repaired database to disk (or wait for the  #
# automatic copy):  /p1mon/scripts/P1DbCopy --allcopy2disk         #
####################################################################

import argparse
import datetime
import os
import sqlite3
import sys

DB_DEFAULT  = '/p1mon/mnt/ramdisk/e_historie.db'
BACKUP_DIR  = '/p1mon/data/'
T_MIN, T_HOUR, T_DAY, T_MONTH, T_YEAR = 'e_history_min', 'e_history_uur', 'e_history_dag', 'e_history_maand', 'e_history_jaar'
TOLERANCE   = 0.0015       # m3, the meter has a resolution of 0.001
MAX_HOUR_GAP = datetime.timedelta( hours=3 ) # reading of an earlier hour may be used over a gap of 3 hours.


def parse_args( argv=None ):
    p = argparse.ArgumentParser( description='Repair gas usage in the P1 Monitor history database.' )
    p.add_argument( '--db',          default=DB_DEFAULT, help='history database (default: ' + DB_DEFAULT + ')' )
    p.add_argument( '--apply',       action='store_true', help='write the changes, without this option nothing is changed' )
    p.add_argument( '--from',        dest='from_date', default=None, metavar='YYYY-MM-DD', help='first day to repair' )
    p.add_argument( '--to',          dest='to_date',   default=None, metavar='YYYY-MM-DD', help='last day to repair' )
    p.add_argument( '--max-day-m3',  type=float, default=50.0, help='larger daily usage is not repaired, default 50' )
    p.add_argument( '--max-hour-m3', type=float, default=20.0, help='larger hourly usage is not repaired, default 20' )
    p.add_argument( '--backup-dir',  default=None, help='where the backup is made (default ' + BACKUP_DIR + ' or next to the database)' )
    p.add_argument( '-v', '--verbose', action='store_true', help='list every changed hour' )
    p.add_argument( '--today',       default=None, help=argparse.SUPPRESS ) # for tests
    return p.parse_args( argv )


def _f( value ):
    return float( value ) if value is not None else 0.0


def analyse( con, today, from_date=None, to_date=None, max_day=50.0, max_hour=20.0 ):
    """Find everything that has to change. Returns a dict, the database is not changed."""
    today_s = today.isoformat()
    in_range = lambda d: d < today_s and ( from_date is None or d >= from_date ) and ( to_date is None or d <= to_date )

    day_rows   = con.execute( 'select timestamp, VERBR_GAS_2421, VERBR_GAS_X from ' + T_DAY   + ' order by timestamp' ).fetchall()
    hour_rows  = con.execute( 'select timestamp, VERBR_GAS_2421, VERBR_GAS_X from ' + T_HOUR  + ' order by timestamp' ).fetchall()
    month_rows = con.execute( 'select timestamp, VERBR_GAS_X from ' + T_MONTH + ' order by timestamp' ).fetchall()
    year_rows  = con.execute( 'select timestamp, VERBR_GAS_X from ' + T_YEAR  + ' order by timestamp' ).fetchall()

    result = { 'day': [], 'hour': [], 'month': [], 'year': [], 'minute': [], 'skipped': [] }

    # last valid (above 0) reading in the hour table for every day, used when the day reading is 0.
    last_hour_reading = {}
    for ts, reading, _x in hour_rows:
        if _f( reading ) > 0:
            last_hour_reading[ts[0:10]] = _f( reading )

    day_info = { ts[0:10]: ( ts, _f( reading ), _f( x ) ) for ts, reading, x in day_rows }

    def day_reading( date ):
        info = day_info.get( date )
        if info and info[1] > 0:
            return info[1]
        return last_hour_reading.get( date, 0.0 )

    # ---- days ----
    final_day_value = { date: info[2] for date, info in day_info.items() }
    for date in sorted( day_info ):
        if not in_range( date ):
            continue
        ts, _reading, stored = day_info[date]
        previous = ( datetime.date.fromisoformat( date ) - datetime.timedelta( days=1 ) ).isoformat()
        if previous not in day_info:
            result['skipped'].append( ( date, 'no record for the day before' ) )
            continue
        r_now, r_before = day_reading( date ), day_reading( previous )
        if r_now <= 0 or r_before <= 0:
            result['skipped'].append( ( date, 'no valid gas meter reading' ) )
            continue
        new = round( r_now - r_before, 3 )
        if new < 0:
            result['skipped'].append( ( date, 'meter reading went down (meter replaced?)' ) )
            continue
        if new > max_day:
            result['skipped'].append( ( date, 'more than ' + str( max_day ) + ' m3 (meter replaced?)' ) )
            continue
        if abs( new - stored ) > TOLERANCE:
            result['day'].append( ( ts, stored, new ) )
            final_day_value[date] = new

    # ---- hours ----
    last_valid = None  # ( datetime, reading )
    for ts, reading, stored in hour_rows:
        moment, reading, stored = datetime.datetime.strptime( ts[0:13], '%Y-%m-%d %H' ), _f( reading ), _f( stored )
        date = ts[0:10]
        new  = None
        if reading > 0:
            if last_valid is not None and moment - last_valid[0] <= MAX_HOUR_GAP:
                delta = round( reading - last_valid[1], 4 )
                if delta < 0:
                    result['skipped'].append( ( ts, 'hour: meter reading went down' ) )
                elif delta > max_hour:
                    result['skipped'].append( ( ts, 'hour: more than ' + str( max_hour ) + ' m3' ) )
                else:
                    new = delta
            elif stored > max_hour or stored < 0:
                new = 0.0 # nothing to calculate with, but an impossible value is removed
            last_valid = ( moment, reading )
        else:
            new = 0.0     # no reading, the value that was stored is a spike or 0 anyway
        if new is not None and in_range( date ) and abs( new - stored ) > TOLERANCE:
            result['hour'].append( ( ts, stored, new ) )

    # ---- months and years, only where a repaired day or month is in ----
    changed_months = { ts[0:7] for ts, _o, _n in result['day'] }
    final_month_value = {}
    for ts, stored in month_rows:
        key = ts[0:7]
        stored = _f( stored )
        final_month_value[key] = stored
        if key in changed_months:
            days = [ v for d, v in final_day_value.items() if d[0:7] == key ]
            if days:
                new = round( sum( days ), 3 )
                if abs( new - stored ) > TOLERANCE:
                    result['month'].append( ( ts, stored, new ) )
                    final_month_value[key] = new
    changed_years = { ts[0:4] for ts, _o, _n in result['month'] }
    for ts, stored in year_rows:
        key = ts[0:4]
        if key in changed_years:
            months = [ v for m, v in final_month_value.items() if m[0:4] == key ]
            if months:
                new = round( sum( months ), 3 )
                if abs( new - _f( stored ) ) > TOLERANCE:
                    result['year'].append( ( ts, _f( stored ), new ) )

    # ---- minute records: the start record of a day was overwritten with a higher value ----
    try:
        dates = [ r[0] for r in con.execute( 'select distinct substr(timestamp,1,10) from ' + T_MIN ).fetchall() ]
    except sqlite3.Error:
        dates = []
    for date in sorted( dates ):
        if date >= today_s or day_info.get( date ) is None or day_info[date][1] <= 0:
            continue
        row = con.execute( 'select timestamp, VERBR_GAS_2421 from ' + T_MIN +
            " where substr(timestamp,1,10) = ? and VERBR_GAS_2421 > 0 order by timestamp desc limit 1", ( date, ) ).fetchone()
        if row and _f( row[1] ) - day_info[date][1] > TOLERANCE:
            result['minute'].append( ( row[0], _f( row[1] ), day_info[date][1] ) )

    return result


def write_changes( con, result ):
    """Write everything from analyse() in one transaction."""
    con.execute( 'BEGIN IMMEDIATE' )
    try:
        for table, key in ( ( T_DAY, 'day' ), ( T_HOUR, 'hour' ), ( T_MONTH, 'month' ), ( T_YEAR, 'year' ) ):
            for ts, _old, new in result[key]:
                con.execute( 'update ' + table + ' set VERBR_GAS_X = ? where timestamp = ?', ( new, ts ) )
        for ts, _old, new in result['minute']:
            con.execute( 'update ' + T_MIN + ' set VERBR_GAS_2421 = ? where timestamp = ?', ( new, ts ) )
        con.commit()
    except Exception:
        con.rollback()
        raise


def make_backup( db_path, backup_dir=None ):
    if backup_dir is None:
        backup_dir = BACKUP_DIR if os.path.isdir( BACKUP_DIR ) else os.path.dirname( os.path.abspath( db_path ) )
    name = os.path.basename( db_path ) + '.gasrepair-' + datetime.datetime.now().strftime( '%Y%m%d-%H%M%S' )
    path = os.path.join( backup_dir, name )
    src, dst = sqlite3.connect( db_path, timeout=30 ), sqlite3.connect( path )
    with dst:
        src.backup( dst ) # consistent copy, also while P1 Monitor writes
    dst.close()
    src.close()
    return path


def print_report( result, verbose=False, out=print ):
    out( 'Days to repair   : ' + str( len( result['day'] ) ) )
    for ts, old, new in result['day']:
        out( '    ' + ts[0:10] + '   ' + format( old, '8.3f' ) + ' -> ' + format( new, '8.3f' ) + ' m3' )
    out( 'Hours to repair  : ' + str( len( result['hour'] ) ) )
    shown = result['hour'] if verbose else sorted( result['hour'], key=lambda r: -abs( r[1] - r[2] ) )[0:10]
    for ts, old, new in shown:
        out( '    ' + ts[0:13] + 'h  ' + format( old, '9.3f' ) + ' -> ' + format( new, '7.3f' ) + ' m3' )
    if not verbose and len( result['hour'] ) > len( shown ):
        out( '    ... the ' + str( len( shown ) ) + ' biggest changes are shown, use -v for all' )
    out( 'Months to repair : ' + str( len( result['month'] ) ) )
    for ts, old, new in result['month']:
        out( '    ' + ts[0:7] + '      ' + format( old, '8.3f' ) + ' -> ' + format( new, '8.3f' ) + ' m3' )
    out( 'Years to repair  : ' + str( len( result['year'] ) ) )
    for ts, old, new in result['year']:
        out( '    ' + ts[0:4] + '         ' + format( old, '8.3f' ) + ' -> ' + format( new, '8.3f' ) + ' m3' )
    out( 'Minute records   : ' + str( len( result['minute'] ) ) + ' (overwritten start value of a day, last 31 days)' )
    for ts, old, new in result['minute']:
        out( '    ' + ts + '   ' + format( old, '10.3f' ) + ' -> ' + format( new, '10.3f' ) )
    if result['skipped']:
        out( 'Not repaired    : ' + str( len( result['skipped'] ) ) + ' (no usable data, left as it was)' )
        for what, why in result['skipped'][0:15]:
            out( '    ' + what + '   ' + why )
        if len( result['skipped'] ) > 15:
            out( '    ... and ' + str( len( result['skipped'] ) - 15 ) + ' more' )


def main( argv=None ):
    args = parse_args( argv )
    if not os.path.isfile( args.db ):
        sys.exit( 'Database not found: ' + args.db )
    today = datetime.date.fromisoformat( args.today ) if args.today else datetime.date.today()

    con = sqlite3.connect( args.db, timeout=30 )
    try:
        result = analyse( con, today, args.from_date, args.to_date, args.max_day_m3, args.max_hour_m3 )
    except sqlite3.Error as e:
        sys.exit( 'This does not look like a P1 Monitor history database: ' + str( e ) )

    print_report( result, args.verbose )
    total = sum( len( result[k] ) for k in ( 'day', 'hour', 'month', 'year', 'minute' ) )
    if total == 0:
        print( '\nNothing to repair.' )
        return 0
    if not args.apply:
        print( '\nDry run, nothing was changed. Add --apply to make a backup and write these changes.' )
        return 0

    backup = make_backup( args.db, args.backup_dir )
    print( '\nBackup written to ' + backup )
    write_changes( con, result )
    con.close()
    print( 'Repaired ' + str( total ) + ' records in ' + args.db )
    print( 'Write the database to disk now, or wait for the automatic copy:  /p1mon/scripts/P1DbCopy --allcopy2disk' )
    return 0


if __name__ == '__main__':
    sys.exit( main() )
