<?php
include_once '/p1mon/www/util/page_header.php';
include_once '/p1mon/www/util/p1mon-util.php';
include_once '/p1mon/www/util/page_menu.php';
include_once '/p1mon/www/util/check_display_is_active.php';
include_once '/p1mon/www/util/weather_info.php';
include_once '/p1mon/www/util/pageclock.php';
include_once '/p1mon/www/util/fullscreen.php';
include_once '/p1mon/www/util/highchart.php';

if ( checkDisplayIsActive(19) == false) { return; }

?>
<!doctype html>
<html lang="<?php echo strIdx( 370 )?>"> 
<head>
<meta name="robots" content="noindex">
<title>P1-monitor <?php echo strIdx( 779 )?></title>
<meta http-equiv="Content-Type" content="text/html; charset=utf-8">
<link rel="shortcut icon" type="image/x-icon" href="/favicon.ico">
<link type="text/css" rel="stylesheet" href="./css/p1mon.css">
<link type="text/css" rel="stylesheet" href="./font/roboto/roboto.css">

<script defer src="./font/awsome/js/all.js"></script>
<script src="./js/jquery.min.js"></script>

<script src="./js/highstock-link/highstock.js"></script>
<script src="./js/highstock-link/highcharts-more.js"></script>
<script src="./js/highstock-link/modules/accessibility.js"></script>

<script src="./js/hc-global-options.js"></script>
<script src="./js/p1mon-util.js"></script>
<script src="./js/moment-link/moment-with-locales.min.js"></script>

<script>

const text_hour     = "<?php echo strIdx( 129 );?>";
const text_day      = "<?php echo strIdx( 135 );?>";
const text_days     = "<?php echo strIdx( 122 );?>";
const text_week     = "<?php echo strIdx( 144 );?>";
const text_month    = "<?php echo strIdx( 131 );?>";
const text_months   = "<?php echo strIdx( 123 );?>";
const text_unknown  = "<?php echo strIdx( 269 );?>";
const text_15min    = "<?php echo strIdx( 356 );?>";
const text_low_price = "<?php echo strIdx( 796 );?>";
const text_high_price = "<?php echo strIdx( 797 );?>";
const text_low_high_prices = "<?php echo strIdx( 798 );?>";

const provider_id   = '<?php echo config_read(236);?>'
const provider_json = '<?php echo config_read(235);?>'

const today_text      = '<?php echo strIdx(330);?>'
const yesterday_text  = '<?php echo strIdx(331);?>'
const tomorrow_text   = '<?php echo strIdx(332);?>'
const total_text      = '<?php echo strIdx(140);?>'
const data_not_yet_available = '<?php echo strIdx(799);?>'

const language_index      = '<?php echo config_read(148);?>'

var GPriceData          = [];
var GPriceDataLow       = [];
var GPriceDataHigh      = [];
var seriesVisibility    = [true,true,true]
var lowestPctPrice      = 0;
var highestPctPrice     = 0;
var chartTitle          = total_text
var urlInterval         = '15min'
var urlIntervalText     = text_15min
var urlPeriod           =  "today"
var highLowPct          = 0.05
var energyProviderName  = "?"
var showNoDataMessage
var lastLoopExecuted   = 0

function setLanguage() {
    switch (language_index) {
        case '1':
            moment.locale('en');
            break;
        case '2':
            moment.locale('fr');
            break;
        default:
            moment.locale('nl');
    }
};

function setChartTitle( pct_text ) {

    var chart = $('#TariffChart').highcharts();
    if( typeof(chart) !== 'undefined') {
    
        chart.setTitle(
            { 
                text: chartTitle,
                style: {
                    color: '#6E797C',
                    fontSize: '20px',
                    fontFamily: 'robotomedium',
                    fontWeight: 'bold'
                },
                subtitle: {
                    text: 'Subtitle'
                }
            }, // subtitle 
            { 
                text: energyProviderName + " " + pct_text
            }
        );
    }

};

function removeSeries() {

		var chart = $('#TariffChart').highcharts();
        var seriesLength = chart.series.length;
    
        for(var i = seriesLength -1; i >-1; i--) {
            chart.series[i].remove();
        }

        // empty buffers
        GPriceData.length = 0;
        GPriceDataLow.length = 0; 
        GPriceDataHigh.length = 0; 
};

function addSeries() {

    var chart = $('#TariffChart').highcharts();
    
    chart.addSeries(
        {
        type: 'line',
        lineWidth: 2,
        data: GPriceData,
        yAxis: 0,
        id: 'price',
        visible: seriesVisibility[0],
        name: '<?php echo strIdx(760);?>',
        color:'#f2ba0f',
        step: 'center'
    });

    chart.addSeries(
    {
        lineWidth: 0,
        type: 'area',
        data: GPriceDataLow,
        yAxis: 0,
        id: 'pricelow',
        visible: seriesVisibility[1],
        name: 'low',
        color: 'rgba(19, 226, 19, 0.5)',
        step: 'center',
        
    });

    chart.addSeries(
    {
        lineWidth: 0,
        type: 'area',
        data: GPriceDataHigh,
        yAxis: 0,
        id: 'priceHigh',
        visible: seriesVisibility[2],
        name: 'low',
        color: 'rgba(234, 22, 22, 0.5)',
        step: 'center'
    });
  
};

function showNoData(show=true) {  

    var chart = $('#TariffChart').highcharts(); 

    if ( show === true ) {
        showNoDataMessage = chart.renderer.text(data_not_yet_available, 350, 200 )  
        .css({
            color: '#4572A7',
            fontSize: '16px'
        }).add();
        if ( showNoDataMessage !== undefined ) {
            setTimeout( function() {
                if ( showNoDataMessage !== undefined ) {
                    showNoDataMessage.destroy()
                    showNoDataMessage = undefined
                }
            }, 5000);
        }
    } else {
        if ( showNoDataMessage !== undefined ) {
            showNoDataMessage.destroy()
            showNoDataMessage = undefined
        }  
    }
};

function calculateRanges( jsondata ) {

    lowestPctPrice  = 0 
    highestPctPrice = 0

    indexPct = Math.ceil( jsondata.length * highLowPct ) // 5% tot 8% 
   
    let newArray = jsondata.slice();
    newArray.sort((a, b) => a[2] - b[2]); 

    lowestPctPrice = newArray[indexPct-1][2]
    highestPctPrice = newArray[jsondata.length -indexPct][2] 
             
};


function readJsonApiStatus() { 

    $.getScript( "/api/v1/status/142", function( data, textStatus, jqxhr ) {
      try {

            
        var jsondata = JSON.parse(data);
        var p = JSON.parse(jsondata[0][1]);

        if ( urlInterval == '15min') { 
            $('#current_price').text("€ " + p['today']['price_current']['price_quarter'].toFixed(3) );
        } else if ( urlInterval == 'hour') {
            $('#current_price').text("€ " + p['today']['price_current']['price_hour'].toFixed(3) );
        } else {
            $('#current_price').text("€ ?" );
        }
       
        if ( urlPeriod != 'total ') {
        
            if ( urlInterval == '15min') { 
                $('#lowest_price').text("€ " + p[urlPeriod]['price_low']['price_quarter'].toFixed(3) + " kWh");
                $('#lowest_price_timestamp').text( p[urlPeriod]['price_low']['time_quarter'] );
                $('#highest_price').text("€ " + p[urlPeriod]['price_high']['price_quarter'].toFixed(3) + " kWh");
                $('#highest_price_timestamp').text( p[urlPeriod]['price_high']['time_quarter'] );
                $('#average_price').text("€ " + p[urlPeriod]['price_average']['price_quarter'].toFixed(3));

            } else if ( urlInterval == 'hour') {
                $('#lowest_price').text("€ " + p[urlPeriod]['price_low']['price_hour'].toFixed(3) + " kWh" );
                $('#lowest_price_timestamp').text( p[urlPeriod]['price_low']['time_hour'])
                $('#highest_price').text("€ " + p[urlPeriod]['price_high']['price_hour'].toFixed(3) + " kWh");
                $('#highest_price_timestamp').text( p[urlPeriod]['price_high']['time_hour'] );
                $('#average_price').text("€ " + p[urlPeriod]['price_average']['price_hour'].toFixed(3));

            } else {
                $('#lowest_price').text("€ ? kWh" );
                $('#lowest_price_timestamp').text("??:?? - ??-??");
                $('#highest_price').text("€ ? kWh" );
                $('#highest_price_timestamp').text("??:?? - ??-??");
                $('#highest_price').text("€ ? kWh" );
                $('#highest_price_timestamp').text("??:?? - ??-??");
            }

        } 
       

      } catch(err) {}
   });
};


function readJsonApiTariff( range_timestamp="" ){

    var chart = $('#TariffChart').highcharts(); 

    // max records in database after cleaning 1096 x 24 x 4 = 105216, 
    // so 106000 as max value is enough
    
    showNoData(show=false)
    removeSeries()
    addSeries()
    //setRange()
  
    range = ""
    if ( range_timestamp.length > 0 ) {
        range = "?range=" + range_timestamp
    }

    $.getScript( "/api/v1/energytariff/" + urlInterval + range, function( data, textStatus, jqxhr ) {
        
    try {
            
        var jsondata = JSON.parse(data); 
       
        if ( jsondata.length == 0 ) {
            showNoData()
            return 
        }
        
        calculateRanges( jsondata ) 
       
        var item;
        for (var j = jsondata.length; j > 0; j--){

            item    = jsondata[ j-1 ];
            item[1] = item[1] * 1000;   // HighChart likes msecs.
            GPriceData.push ( [item[1], item[2]]);

            if (item[2] <= lowestPctPrice ) {
                GPriceDataLow.push ( [ item[1], item[2] ]);
            } else {
                    GPriceDataLow.push ( [ item[1], 0 ]); 
            }
            if ( item[2] >= highestPctPrice ) {
                GPriceDataHigh.push ( [item[1], item[2] ]);
            } else {
                GPriceDataHigh.push ( [item[1], 0 ]);
            }
       
        }

        updateData();
            
      } catch(err) {
        console.log(err);
      }
   });
}

function timeString(time_epoc){
    
    // use 60 or 15 min time difference depending on the interval selected.
    minutes = 60 
    if ( urlInterval == '15min') { 
        minutes = 15
    }
    
    var dateStart = new Date(time_epoc);
    var dateEnd = new Date(dateStart.getTime() + (minutes * 60000) );
    r = dateStart.toTimeString().substring(0, 5) + "-" + dateEnd.toTimeString().substring(0, 5);
    
    return r;

}

function updateData() {
   
    var chart = $('#TariffChart').highcharts();
    
    if( typeof(chart) !== 'undefined') {
        chart.series[0].setData( GPriceData )
        chart.series[1].setData( GPriceDataLow )
        chart.series[2].setData( GPriceDataHigh )
    }

    //chart.xAxis[0].removePlotBand('plot-line-1');
    chart.xAxis[0].addPlotLine({
        dashStyle: 'DashDot',
        color: '#040404',
        value: getTimestamp(),
        width: 1.5,
        id: 'plot-line-1'
    });

    if( typeof(GPriceData) !== 'undefined') {
        chart.xAxis[0].setExtremes(GPriceData[0][0], GPriceData[GPriceData.length-1][0]);
        chart.xAxis[0].update(); 
    }
}

function loadDataPerPeriod() {

        //console.log("period = ", urlPeriod )

        if (urlPeriod == "total" ) {
            hideStuff('details');
            chartTitle = capitalize(total_text);
            setChartTitle( pct_text = "(" + highLowPct*100 + "% " + text_low_high_prices + ")" );
            readJsonApiTariff( range_timestamp="" );
        }

        if (urlPeriod == "yesterday" ) {
            timestamp = moment().add(-1, 'days').format('DD-MM-YYYY');
            chartTitle = capitalize(yesterday_text + " " + timestamp)  // + " (" + highLowPct*100 + "% " + text_low_high_prices + " )";
            setChartTitle( pct_text = "(" + highLowPct*100 + "% " + text_low_high_prices + ")" );
            readJsonApiTariff( range_timestamp = moment().add(-1, 'days').format('YYYY-MM-DD') );
            showStuff('details');
        } 

         if (urlPeriod == "today" ) {
            timestamp = moment().format('DD-MM-YYYY');
            chartTitle = capitalize( today_text  + " " + timestamp ) //+ " (" + highLowPct*100 + "% " + text_low_high_prices + " )";
            setChartTitle( pct_text = "(" + highLowPct*100 + "% " + text_low_high_prices + ")" );
            readJsonApiTariff( range_timestamp = moment().format('YYYY-MM-DD') );
            showStuff('details');
        } 

        if (urlPeriod == "tomorrow" ) {
            timestamp = moment().add(1, 'days').format('DD-MM-YYYY');
            chartTitle = capitalize( tomorrow_text + " " + timestamp ) //+ " (" + highLowPct*100 + "% " + text_low_high_prices + " )";
            setChartTitle( pct_text = "(" + highLowPct*100 + "% " + text_low_high_prices + ")" );
            readJsonApiTariff( range_timestamp = moment().add(1, 'days').format('YYYY-MM-DD') )
            showStuff('details');
        } 

        readJsonApiStatus()
 
}

// change items with the marker #PARAMETER
function createTariffChart() {
    Highcharts.stockChart('TariffChart', {
        chart: {
            style: {
                fontFamily: 'robotomedium',
                fontSize: '14px'
            },
            backgroundColor: '#ffffff',
            renderTo: 'container',
            type: 'column',
            borderWidth: 0
            },
            rangeSelector: {
            inputEnabled: false,
            buttonSpacing: 5, 
            buttons: [
                 {
                    text: urlIntervalText,
                    events: {
                        click: function () {
                           
                            let chart = $('#TariffChart').highcharts();
                            if ( urlInterval == '15min') {
                                urlInterval = 'hour';
                                chart.rangeSelector.buttons[0].attr({ text: text_hour });
                            } else {
                                urlInterval = '15min';
                                chart.rangeSelector.buttons[0].attr({ text: text_15min });
                            }    
                            loadDataPerPeriod()
                            toLocalStorage('energy-tariff-interval',urlInterval);
                      
                        }
                    }
                },
                {
                    text: yesterday_text,
                    events: {
                        click: function () {
                            urlPeriod = "yesterday";
                            loadDataPerPeriod();
                        }
                    }
                },
                {
                    text: today_text,
                    events: {
                        click: function () {
                            urlPeriod = "today";
                            loadDataPerPeriod();
                        }
                    }
                },
                {
                    text: tomorrow_text,
                    events: {
                        click: function () {
                            urlPeriod = "tomorrow";
                            loadDataPerPeriod();
                        }
                    }
                },
                {
                    text: total_text,
                    events: {
                        click: function () {
                            urlPeriod = "total";
                            loadDataPerPeriod();
                        }
                    }
                },
                {
                    text: "1%",
                    events: {
                        click: function () {
                            highLowPct  = 0.01;
                            loadDataPerPeriod();
                            toLocalStorage('energy-tariff-pct',highLowPct);
                        }
                    }
                },
                {
                    text: "5%",
                    events: {
                        click: function () {
                            highLowPct  = 0.05
                            loadDataPerPeriod()
                            toLocalStorage('energy-tariff-pct',highLowPct);
                        }
                    }
                },
                {
                    text: "10%",
                    events: {
                        click: function () {
                            highLowPct  = 0.10
                            loadDataPerPeriod()
                            toLocalStorage('energy-tariff-pct',highLowPct);
                        }
                    }
                },
                {
                    text: "15%",
                    events: {
                        click: function () {
                            highLowPct  = 0.15
                            loadDataPerPeriod()
                            toLocalStorage('energy-tariff-pct',highLowPct);
                        }
                    }
                },
                
            ],
            buttonTheme: { 
                r: 3,
                fill: '#F5F5F5',
                stroke: '#DCE1E3',
                'stroke-width': 1,
                width: 65,
                style: {
                    color: '#6E797C',
                    fontWeight: 'normal'
                },
                states: {
                    hover: {
                        fill: '#F5F5F5',
                        style: {
                            color: '#10D0E7'
                        }
                    },
                    select: {
                        //fill: '#DCE1E3',
                        fill: '#4510f3',
                        //stroke: '#DCE1E3',
                        stroke: '#d9f007',
                        'stroke-width': 1,
                        style: {
                            color: '#384042',
                            //color: '#e80c0c',
                            fontWeight: 'normal'
                        }
                    }
                  
                }
            }  
        },
        plotOptions :{
            series :{
                minPointLength: 1, // hack to show tooltip in zero values.
            },

        },
        exporting: { enabled: false },
        xAxis: {
            type: 'datetime',
            dateTimeLabelFormats: {
                minute: '%H:%M<br>%a.',
                hour: '%H:%M',
                day: "%a.<br>%e %b.",
                month: '%b.<br>%y',
                year: '%y'
            },
            labels: {
                step: 1
            },
            lineColor: '#6E797C',
            lineWidth: 1
        },
            
            yAxis:[ 
                {
                    tickInterval: 0.05,
                    title: false,
                    gridLineColor: '#6E797C',
                    gridLineDashStyle: 'longdash',
                    lineWidth: 0,
                    offset: 0,
                    opposite: false,
                    labels: {
                        //useHTML: true, //fix see through axis values.
                        format: '€ {value:.2f}',
                        style: {
                            color: '#6E797C'
                        },
                    },
                    plotLines: [{
                        value: 0,
                        width: 1,
                        color: '#6E797C'
                    }]
                },
                { 
                    title: false,
                    opposite: true,
                    gridLineDashStyle: 'longdash',
                    gridLineColor: '#6E797C',
                    gridLineWidth: 1,
                    labels: {
                    format: '{value}°C',
                        style: {
                            color: '#384042'
                        }
                    },
                }
            ],
            tooltip: {
                useHTML: false,
                style: {
                    padding: 3,
                    color: '#6E797C'
                },
                formatter: function() {

                    var chart = $('#TariffChart').highcharts();
                    var s  = '<b>'+ Highcharts.dateFormat('%A<br>%Y-%m-%d %H:%M', this.x) +'</b>';
                    var kwh_cost = null;

                    for (var i=0, tot=chart.get('price').data.length; i < tot; i++) {
                        if ( chart.get('price').data[i].x == this.key ) { //found time and dataset
                            kwh_cost = chart.get('price').data[i].y
                        break;
                        }
                    }

                    if ( $('#TariffChart').highcharts().series[0].visible === true && kwh_cost != null ) {
                        s += '<br/>&nbsp;&euro;&nbsp' + kwh_cost.toFixed(3);
                    }

                return s;
            },
            backgroundColor: '#F5F5F5',
            borderColor: '#DCE1E3',
            crosshairs: [true, true],
            borderWidth: 1
            }, 
            lang: {
                noData: "<?php echo ucfirst(strIdx( 425 ))?>"
            },
            noData: {
                style: {
                    fontFamily: 'robotomedium',
                    fontWeight: 'bold',
                    fontSize: '25px',
                    color: '#10D0E7'
                }
            }
    });
}

// update every minute
// only for the current prices not al the data.
function loopFunction() {
   
    if (  Date.now() > lastLoopExecuted  ) {
        lastLoopExecuted = Date.now() + 60000
        readJsonApiStatus()
        updateData()
    }
}

$(function() {
    setLanguage();
    
    Highcharts.setOptions({
        global: {
            useUTC: false
        },
        time: {
            useUTC: false
        },
        lang: <?php hc_language_json(); ?>
    });

    screenSaver( <?php echo config_read(79);?> ); // to enable screensaver for this screen.
   
    if ( $('#TariffChart').highcharts() == null) {
        
        highLowPct = getLocalStorage('energy-tariff-pct')
        urlInterval = getLocalStorage('energy-tariff-interval')
        
        if ( urlInterval == "hour" ) {
            urlInterval = "hour"
        } else {
            urlInterval = "15min"
        }
        if ( highLowPct == null ) {
            highLowPct = 0.05  // failsave 
        }

        hideStuff('loading-data');
        createTariffChart();
        loadDataPerPeriod()
    
        let data = JSON.parse(provider_json); 
        energyProviderName = data.find(item => item.id === provider_id ).name;

        setChartTitle()

        let chart = $('#TariffChart').highcharts(); 
        if ( urlInterval == "hour" ) {
            chart.rangeSelector.buttons[0].attr({ text: text_hour });
        } else {
            chart.rangeSelector.buttons[0].attr({ text: text_15min });
        }

        setInterval( loopFunction, 1000 ); // update loop.
    }  

});

</script>
</head>
<body>

<?php page_header();?>

<div class="top-wrapper-2">
    <div class="content-wrapper pad-13">
       <!-- header 2 -->
       <?php pageclock(); ?>
       <span class="pad-13">
       <?php weather_info(); ?>
        </span>
    </div>
</div>

<div class="mid-section">
    <div class="left-wrapper">
        <?php page_menu(14); ?>
        <?php fullscreen(); ?>
    </div> 
    <div class="mid-content-2 pad-13">
    <!-- links -->
        <div class="frame-2-top">

            <div class="rTable">
                <div class="rTableRow text-10">
                    <div class="rTableCell text-2">
                        <?php echo ucfirst(strIdx( 779 ))?>
                    </div>
                    <div class="rTableCell" style="text-align: right;">
                        <span>
                            <img class="pos-58" alt="epexprijzen.nl logo" src="./img/epexprijzen-logo.png" width="24" height="30">
                        </span>
                        <span class="pos-59">
                            <?php echo ucfirst(strIdx( 800 ))?>
                        </span>
                    </div>
                </div> 

            </div>
        </div>

        <div class="frame-2-bot"> 
         <!-- day values start -->
        <p></p>
        <div class="rTable center-1 text-10" style="width:70%" id="details">
            <div class="rTableRow">
                <div class="rTableCell" style="width:15%">
                    <div class="rTableRow">
                        <?php echo ucfirst(strIdx( 801 ))?>
                    </div>
                    <div class="rTableRow text-11" id="current_price">
                        € -
                    </div>
                    <div class="rTableRow">
                        kWh
                    </div>
                </div>
                <div class="rTableCell" style="width:20%">
                    <div class="rTableRow">
                        <?php echo ucfirst(strIdx( 802 ))?>
                    </div>
                    <div class="rTableRow text-11" id="lowest_price_timestamp">
                        -
                    </div>
                    <div class="rTableRow" id="lowest_price">
                        € 
                    </div>
                </div>
                <div class="rTableCell" style="width:20%">
                    <div class="rTableRow">
                        <?php echo ucfirst(strIdx( 803 ))?>
                    </div>
                    <div class="rTableRow text-11" id="highest_price_timestamp">
                        -
                    </div>
                    <div class="rTableRow" id="highest_price" >
                        € -
                    </div>
                </div>
                 <div class="rTableCell" style="width:15%">
                   <div class="rTableRow">
                        <?php echo ucfirst(strIdx( 804 ))?>
                    </div>
                    <div class="rTableRow text-11" id="average_price">
                        € -
                    </div>
                    <div class="rTableRow">
                        kWh
                    </div>
                </div>
            </div>
        </div>
        <!-- day values end -->
        <p></p>
        <div id="TariffChart" style="width:100%; height:480px;"></div>
        </div>
</div>
</div>
<div id="loading-data"><img src="./img/ajax-loader.gif" alt="<?php echo strIdx( 295 )?>" height="15" width="128"></div>

</body>
</html>
