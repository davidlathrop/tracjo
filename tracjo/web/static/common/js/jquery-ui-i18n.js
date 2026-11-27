jQuery(function($){
  // TRANSLATOR: Format in month heading in the datepicker, extracts yearSuffix
  // and showMonthAfterYear
  var formatMonth = _("$month$year");
  $.datepicker.setDefaults({
    // TRANSLATOR: Link that closes the datepicker
    closeText: _("Done"),
    // TRANSLATOR: Link to the previous month in the datepicker
    prevText: _("Prev"),
    // TRANSLATOR: Link to the next month in the datepicker
    nextText: _("Next"),
    // TRANSLATOR: Link to the current day in the datepicker
    currentText: _("Today"),
    monthNames: jquery_ui.month_names.wide,
    monthNamesShort: jquery_ui.month_names.abbreviated,
    dayNames: jquery_ui.day_names.wide,
    dayNamesShort: jquery_ui.day_names.abbreviated,
    dayNamesMin: jquery_ui.day_names.narrow,
    // TRANSLATOR: Heading for the week-of-the-year column in the datepicker
    weekHeader: _("Wk"),
    yearSuffix: $.format(formatMonth, {month: '', year: ''}),
    dateFormat: jquery_ui.date_format,
    firstDay: jquery_ui.first_week_day,
    isRTL: false,
    showButtonPanel: true,
    showMonthAfterYear: formatMonth.indexOf('$month') >
                        formatMonth.indexOf('$year')
  });
  $.timepicker.setDefaults({
    // TRANSLATOR: Heading of the standalone timepicker
    timeOnlyTitle: _("Choose Time"),
    // TRANSLATOR: Time selector label
    timeText: _("Time"),
    // TRANSLATOR: Time labels in the timepicker
    hourText: _("Hour"), minuteText: _("Minute"), secondText: _("Second"),
    timezoneText: _("Time Zone"),
    // TRANSLATOR: Link to pick the current time in the timepicker
    currentText: _("Now"),
    // TRANSLATOR: Link that closes the timepicker
    closeText: _("Done"),
    timeFormat: jquery_ui.time_format,
    separator: jquery_ui.timepicker_separator,
    timezone: jquery_ui.default_timezone,
    showTimezone: jquery_ui.show_timezone,
    timezoneList: jquery_ui.timezone_list,
    timezoneIso8601: jquery_ui.timezone_iso8601,
    ampm: jquery_ui.ampm,
    amNames: jquery_ui.period_names.am,
    pmNames: jquery_ui.period_names.pm,
    showSecond: true,
    beforeShow: function(input) {
      $(input).val(pickerTime($(input).val()));
    }
  });

  // Tracjo: Django's "P" time format (English) writes 12:00 and 0:00 as
  // "noon" and "midnight" and leaves out zero minutes ("1 p.m."), which
  // the time picker cannot read with its "h:mm tt" format: it would reset
  // the time to 0:00. Before the picker reads the field, spell such a
  // time as the picker does ("12:00 p.m.", "1:00 p.m."), which the server
  // reads as well.
  function pickerTime(text) {
    var names = jquery_ui.hour_names || {};
    if (!names.noon || !text)
      return text;
    var spellings = [[names.noon, "12:00 " + jquery_ui.period_names.pm[0]],
                     [names.midnight, "12:00 " + jquery_ui.period_names.am[0]]];
    for (var i = 0; i < spellings.length; i++) {
      var name = spellings[i][0];
      var end = text.length - name.length;
      if (end >= 0 && text.slice(end) === name &&
          (end === 0 || /\s/.test(text.charAt(end - 1))))
        return text.slice(0, end) + spellings[i][1];
    }
    return text.replace(/(^|\s)(\d{1,2})(\s+\S+)$/, "$1$2:00$3");
  }
});
