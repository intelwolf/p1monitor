#!/usr/bin/env python3
####################################################################
# One time setup of SolarEdge Monitoring API V2 Site Access (OAuth) #
# for homeowners. Writes solaredge_lib.OAUTH_FILE (mode 600).       #
#                                                                   #
# Prepare (once):                                                   #
#  1. Sign in to https://developer.solaredge.com with your          #
#     mySolarEdge login and complete the developer profile (Free    #
#     tier is enough).                                              #
#  2. Create a Site Access application:                             #
#       Service      : Monitoring API                               #
#       Redirect URI : http://localhost:8080/oauth/callback         #
#       Scopes       : SITE_DATA (add DEVICE_DATA if you want it)   #
#     Copy the client id and the client secret (shown only once).   #
#                                                                   #
# Run:  ./solaredge_v2_oauth_setup.py --client-id YOUR_CLIENT_ID    #
#       [--owner p1mon]   (user that runs P1SolarEdgeReader)        #
####################################################################

import argparse
import getpass
import json
import os
import shutil
import sys
import time
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

import requests

import solaredge_lib

AUTHORIZE_URL = 'https://connect.solaredge.com/authorize'
REDIRECT_URI  = 'http://localhost:8080/oauth/callback'


def main():
    p = argparse.ArgumentParser( description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter )
    p.add_argument( '--client-id', required=True )
    p.add_argument( '--scopes', default='SITE_DATA', help='space separated, default: SITE_DATA' )
    p.add_argument( '--redirect-uri', default=REDIRECT_URI, help='must match the application exactly' )
    p.add_argument( '--oauth-file', default=solaredge_lib.OAUTH_FILE )
    p.add_argument( '--owner', default=None, help='chown the token file to this user' )
    args = p.parse_args()

    secret = os.environ.get( 'SOLAREDGE_CLIENT_SECRET' ) or getpass.getpass( 'Client secret: ' )

    query = urlencode( { 'client_id': args.client_id, 'scope': args.scopes, 'redirect_uri': args.redirect_uri },
                       quote_via=quote ) # spaces as %20
    print( '\n1. Open this URL in a browser on any computer and approve access to your site:\n\n' + AUTHORIZE_URL + '?' + query )
    print( '\n2. The browser is then sent to ' + args.redirect_uri + ' which will show an error page,' )
    print( '   that is expected. Copy the FULL address from the address bar and paste it here.\n' )
    callback = input( 'Redirect URL: ' ).strip()

    params = dict( parse_qsl( urlsplit( callback ).query if '?' in callback or '://' in callback else callback.lstrip( '?' ) ) )
    if 'error' in params:
        sys.exit( 'Authorization failed: ' + params['error'] + ' ' + params.get( 'error_description', '' ) )
    code = params.get( 'code' )
    if not code:
        sys.exit( 'No code parameter found in the pasted URL.' )
    site_id = params.get( 'site_id' )

    try:
        content = solaredge_lib.exchange_authorization_code( args.client_id, secret, code, args.redirect_uri,
            site_id=site_id, oauth_file=args.oauth_file )
    except solaredge_lib.SolaredgeAuthError as e:
        sys.exit( str( e ) )
    if args.owner:
        shutil.chown( args.oauth_file, user=args.owner )

    print( '\nSaved to ' + args.oauth_file + ' (site id ' + str( content['site_id'] ) + ').' )
    if content['site_id'] is None:
        print( 'WARNING: no site_id was in the redirect URL, add it to the file by hand.' )


if __name__ == '__main__':
    main()
