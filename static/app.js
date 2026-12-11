'use strict';

const POLL_MS = 15000;
const ITEM_TYPES = {
  hotel: {
    label: 'Lodging',
    icon: '🏨',
    fields: [
      ['name', 'Hotel or property name', 'text', true],
      ['check_in', 'Check-in', 'date'],
      ['check_out', 'Check-out', 'date'],
      ['address', 'Address', 'text'],
      ['confirmation', 'Confirmation number', 'text'],
      ['phone', 'Phone', 'tel'],
      ['url', 'Website or booking link', 'url'],
      ['notes', 'Notes', 'textarea'],
    ],
    summary: ['check_in', 'check_out', 'address', 'confirmation'],
  },
  amtrak: {
    label: 'Amtrak',
    icon: '🚆',
    fields: [
      ['name', 'Train name / route', 'text', true],
      ['train_number', 'Train number', 'text'],
      ['service_date', 'Service date', 'date', true],
      ['depart_from', 'Departing station', 'text'],
      ['arrive_at', 'Arrival station', 'text'],
      ['departure_at', 'Departure', 'datetime-local'],
      ['arrival_at', 'Arrival', 'datetime-local'],
      ['confirmation', 'Booking reference', 'text'],
      ['url', 'Ticket or booking link', 'url'],
      ['notes', 'Notes', 'textarea'],
    ],
    summary: ['train_number', 'service_date', 'depart_from', 'arrive_at', 'departure_at', 'arrival_at', 'confirmation'],
  },
  rental_car: {
    label: 'Rental car',
    icon: '🚗',
    fields: [
      ['name', 'Rental company', 'text', true],
      ['pickup_at', 'Pick-up', 'datetime-local'],
      ['return_at', 'Return', 'datetime-local'],
      ['pickup_location', 'Pick-up location', 'text'],
      ['return_location', 'Return location', 'text'],
      ['confirmation', 'Confirmation number', 'text'],
      ['phone', 'Phone', 'tel'],
      ['notes', 'Notes', 'textarea'],
    ],
    summary: ['pickup_at', 'return_at', 'pickup_location', 'return_location', 'confirmation'],
  },
  activity: {
    label: 'Activity / event',
    icon: '🎟️',
    fields: [
      ['name', 'Activity or event', 'text', true],
      ['provider', 'Provider', 'text'],
      ['start_at', 'Start', 'datetime-local'],
      ['end_at', 'End', 'datetime-local'],
      ['location', 'Location', 'text'],
      ['confirmation', 'Confirmation number', 'text'],
      ['url', 'Website or ticket link', 'url'],
      ['notes', 'Notes', 'textarea'],
    ],
    summary: ['provider', 'start_at', 'end_at', 'location', 'confirmation'],
  },
  restaurant: {
    label: 'Restaurant',
    icon: '🍽️',
    fields: [
      ['name', 'Restaurant name', 'text', true],
      ['reservation_at', 'Reservation time', 'datetime-local'],
      ['location', 'Address', 'text'],
      ['confirmation', 'Reservation reference', 'text'],
      ['phone', 'Phone', 'tel'],
      ['url', 'Website or booking link', 'url'],
      ['notes', 'Notes', 'textarea'],
    ],
    summary: ['reservation_at', 'location', 'confirmation'],
  },
  other: {
    label: 'Other',
    icon: '📌',
    fields: [
      ['name', 'Item name', 'text', true],
      ['start_at', 'Start', 'datetime-local'],
      ['end_at', 'End', 'datetime-local'],
      ['location', 'Location', 'text'],
      ['confirmation', 'Reference', 'text'],
      ['url', 'Website or link', 'url'],
      ['notes', 'Notes', 'textarea'],
    ],
    summary: ['start_at', 'end_at', 'location', 'confirmation'],
  },
  flight: {
    label: 'Flight',
    icon: '✈️',
    fields: [
      ['flight_number', 'Flight number', 'text', true],
      ['flight_date', 'Departure date', 'date', true],
      ['cc', 'CC (comma separated emails)', 'text'],
    ],
    summary: ['flight_number', 'flight_date', 'cc'],
  },
};

const FIELD_LABELS = Object.fromEntries(
  Object.values(ITEM_TYPES).flatMap((config) =>
    config.fields.map(([key, label]) => [key, label])
  )
);
let stationFieldCounter = 0;

function el(id) { return document.getElementById(id); }

function canonicalItemType(type) {
  return type === 'train' ? 'amtrak' : type;
}

function esc(value) {
  return String(value == null ? '' : value).replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}

function localDateInput() {
  const d = new Date();
  const off = d.getTimezoneOffset();
  return new Date(d.getTime() - off * 60000).toISOString().slice(0, 10);
}

function fmtTime(iso, tz) {
  if (!iso) return '—';
  try {
    return new Intl.DateTimeFormat([], {
      timeZone: tz || undefined, hour: '2-digit', minute: '2-digit', hour12: false,
    }).format(new Date(iso));
  } catch (e) {
    return new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', hour12: false });
  }
}

function fmtDay(iso, tz) {
  if (!iso) return '';
  try {
    return new Intl.DateTimeFormat([], {
      timeZone: tz || undefined, weekday: 'short', day: 'numeric', month: 'short',
    }).format(new Date(iso));
  } catch (e) {
    return new Date(iso).toLocaleDateString();
  }
}

function minsBetween(a, b) {
  return Math.round((new Date(a) - new Date(b)) / 60000);
}

function relative(iso, nowIso) {
  if (!iso) return '';
  const diff = (new Date(iso) - new Date(nowIso)) / 60000;
  const abs = Math.abs(diff);
  let text;
  if (abs < 1) text = 'now';
  else if (abs < 60) text = `${Math.round(abs)} min`;
  else if (abs < 60 * 36) text = `${Math.round(abs / 60)} h`;
  else text = `${Math.round(abs / 1440)} d`;
  if (text === 'now') return 'now';
  return diff >= 0 ? `in ${text}` : `${text} ago`;
}

function statusClass(status) {
  const s = (status || '').toLowerCase();
  if (!s) return 'scheduled';
  if (s.includes('cancel') || s.includes('divert')) return 'bad';
  if (s.includes('landed') || s.includes('arrived')) return 'done';
  if (s.includes('en route') || s.includes('enroute') || s.includes('in-flight') || s.includes('active') || s.includes('airborne')) return 'active';
  if (s.includes('delay') || s.includes('hold') || s.includes('return')) return 'warn';
  return 'scheduled';
}

function endpointHtml(label, airport, data, prefix, nowIso) {
  const kind = prefix === 'out' ? 'origin' : 'destination';
  const scheduled = data['scheduled_' + prefix];
  const estimated = data['estimated_' + prefix];
  const actual = data['actual_' + prefix];
  const wheels = data['actual_' + (prefix === 'out' ? 'off' : 'on')];
  const tz = (airport && airport.timezone) || null;
  const display = actual || wheels || estimated || scheduled;
  const displayKind = actual ? 'Actual'
    : wheels ? (prefix === 'out' ? 'Takeoff' : 'Touchdown')
    : estimated ? 'Estimated' : 'Scheduled';
  const code = (airport && (airport.iata || airport.code)) || '—';
  const name = (airport && airport.city) || (airport && airport.name) || '';
  let schedLine = '';
  if (display && scheduled && display !== scheduled) {
    schedLine = `<div class="sched">Scheduled ${fmtTime(scheduled, tz)}</div>`;
  }
  let deltaHtml = '';
  if (display && scheduled) {
    const d = minsBetween(display, scheduled);
    if (d >= 2) deltaHtml = `<span class="delta late">+${d} min</span>`;
    else if (d <= -2) deltaHtml = `<span class="delta early">${d} min</span>`;
  }
  const terminal = data['terminal_' + kind];
  const gate = data['gate_' + kind];
  const metaBits = [];
  if (terminal) metaBits.push(`<span>Terminal <strong>${esc(terminal)}</strong></span>`);
  if (gate) metaBits.push(`<span>Gate <strong>${esc(gate)}</strong></span>`);
  const meta = metaBits.length ? `<div class="meta">${metaBits.join('')}</div>` : '';
  return `<div class="endpoint">
    <div class="label">${label}</div>
    <div class="airport">${esc(code)}${name ? ' · ' + esc(name) : ''}</div>
    <div class="big-time">${fmtTime(display, tz)} ${deltaHtml}</div>
    <div class="sched">${displayKind}${display ? ' · ' + relative(display, nowIso) : ''}${display ? ' · ' + fmtDay(display, tz) : ''}</div>
    ${schedLine}${meta}
  </div>`;
}

function tripSelect(flight, trips) {
  const assignedToArchive = flight.trip_id && !trips.some((trip) => trip.id === flight.trip_id);
  const options = [
    `<option value="">Unassigned</option>`,
    ...(assignedToArchive ? ['<option value="__archived__" selected disabled>Archived trip</option>'] : []),
    ...trips.map((trip) => `<option value="${esc(trip.id)}" ${flight.trip_id === trip.id ? 'selected' : ''}>${esc(trip.name)}</option>`),
  ];
  return `<label class="flight-assignment">Trip
    <select data-action="assign-flight" data-flight-id="${esc(flight.id)}">${options.join('')}</select>
  </label>`;
}

function flightCardHtml(flight, nowIso, trips) {
  const d = flight.data || {};
  const origin = d.origin || {};
  const dest = d.destination || {};
  const expected = flight.expected_destination || {};
  const destCode = dest.iata || dest.code || '';
  const expectedCode = expected.iata || expected.code || '';
  const diverted = !!flight.diverted;
  const route = (origin.iata || origin.code || '???') + ' → ' + (destCode || '???');
  const routeNote = (diverted && expectedCode && expectedCode !== destCode)
    ? ` <span class="card-was">(was ${esc(expectedCode)})</span>` : '';
  const diversionBadge = diverted
    ? `<span class="badge bad">Diverted${destCode ? ' to ' + esc(destCode) : ''}</span>` : '';
  const ident = d.ident || flight.ident;
  const status = d.status || (d.cancelled ? 'Cancelled' : flight.error ? 'No data' : 'Scheduled');
  const progress = (typeof d.progress_percent === 'number' && d.progress_percent > 0 && d.progress_percent < 100)
    ? `<div class="progress"><div style="width:${Math.min(100, d.progress_percent)}%"></div></div>` : '';
  const updated = flight.last_fetched ? relative(flight.last_fetched, nowIso) : 'not yet';
  const err = flight.error ? `<span class="card-error">${esc(flight.error)}</span>` : '';
  const ccHtml = flight.cc ? `<div class="card-cc">CC: ${esc(flight.cc)}</div>` : '';
  return `<article class="card flight-card" data-id="${esc(flight.id)}">
    <div class="card-head">
      <span class="card-ident">${esc(ident)}</span>
      <span class="badge ${statusClass(status)}">${esc(status)}</span>
      ${diversionBadge}
      ${d.airline ? `<span class="card-airline">${esc(d.airline)}</span>` : ''}
      <span class="card-route">${esc(route)}${routeNote}</span>
    </div>
    <div class="times">
      ${endpointHtml('Departure', origin, d, 'out', nowIso)}
      ${endpointHtml('Arrival', dest, d, 'in', nowIso)}
    </div>
    ${progress}${ccHtml}
    <div class="card-foot">
      ${d.aircraft_type ? `<span>${esc(d.aircraft_type)}</span>` : ''}
      ${d.registration ? `<span>${esc(d.registration)}</span>` : ''}
      ${d.source ? `<span>source: ${esc(d.source)}</span>` : ''}
      <span>updated ${esc(updated)}</span>${err}
      <span class="spacer"></span>
      ${tripSelect(flight, trips)}
      <button type="button" data-action="edit-flight">Edit</button>
      <button type="button" data-action="refresh">Refresh</button>
      <button type="button" class="danger" data-action="delete-flight">Remove</button>
    </div>
    ${flightEditFormHtml(flight)}
  </article>`;
}

function flightEditFormHtml(flight) {
  return `<form class="flight-edit-form hidden" data-flight-id="${esc(flight.id)}">
    <div class="flight-edit-grid">
      <label class="field">Flight number
        <input name="ident" value="${esc(flight.ident)}" maxlength="8" required>
      </label>
      <label class="field">Departure date
        <input type="date" name="date" value="${esc(flight.date)}" required>
      </label>
      <label class="field flight-edit-cc">CC (comma separated emails)
        <input name="cc" value="${esc(flight.cc || '')}" maxlength="1000">
      </label>
    </div>
    <div class="form-actions">
      <button type="submit" class="primary">Save flight</button>
      <button type="button" data-action="cancel-form">Cancel</button>
    </div>
  </form>`;
}

function formatItemValue(value) {
  const text = String(value || '');
  return text.replace(/^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}.*)$/, '$1 $2');
}

function itemSummary(item) {
  const config = ITEM_TYPES[canonicalItemType(item.type)] || ITEM_TYPES.other;
  const details = config.summary
    .filter((field) => item[field])
    .map((field) => `<span><b>${esc(FIELD_LABELS[field] || field)}:</b> ${esc(formatItemValue(item[field]))}</span>`)
    .join('');
  return `<div class="item-summary">${details || '<span class="muted">Details not added</span>'}</div>`;
}

function amtrakEventHtml(label, event, suppressOnTime = false) {
  if (!event) return '';
  const time = event.time
    ? `${event.time_type === 'ACTUAL' ? 'Actual' : 'Estimated'} ${fmtTime(event.time, event.time_zone)}`
    : '';
  const scheduled = event.scheduled
    ? ` · scheduled ${fmtTime(event.scheduled, event.time_zone)}` : '';
  let note = event.message || event.status || '';
  if (suppressOnTime && /^on\s*time$/i.test(note)) note = '';
  return `<div class="amtrak-event">
    <span>${esc(label)}</span>
    <strong>${esc(time || note || 'Time unavailable')}</strong>
    ${scheduled ? `<span>${esc(scheduled)}</span>` : ''}
    ${note && time ? `<span>${esc(note)}</span>` : ''}
  </div>`;
}

function amtrakArrivalConfirmed(status) {
  if (!status.arrived) return false;
  const arrival = status.arrival || {};
  if (String(arrival.time_type || '').toUpperCase() === 'ACTUAL') return true;
  if ((arrival.status || '').toLowerCase().includes('arriv')) return true;
  const arrivedAt = String(status.summary || '').match(/\bARRIVED\s+AT\s+([A-Z0-9]+)\b/i);
  const destinationCode = (status.destination || {}).code;
  return !!(arrivedAt && destinationCode
    && arrivedAt[1].toUpperCase() === destinationCode.toUpperCase());
}

function amtrakSummaryDelay(summary) {
  const match = String(summary || '').match(
    /\b(\d+)\s*MIN(?:UTE)?S?\s+(EARLY|LATE)\b/i
  );
  if (!match) return null;
  const minutes = Number(match[1]);
  return match[2].toUpperCase() === 'EARLY' ? -minutes : minutes;
}

function amtrakStatusHtml(item, nowIso) {
  const status = item.amtrak_status;
  if (!status) {
    const error = item.amtrak_status_error
      ? `<span class="card-error">${esc(item.amtrak_status_error)}</span>` : '';
    let message = 'Live status checks run on the service date.';
    if (document.body.dataset.amtrakStatus !== 'true') {
      message = 'Add APISH_API_KEY to .env to enable live status.';
    } else if (item.service_date && item.service_date > localDateInput()) {
      message = `Status checks begin on ${esc(item.service_date)}.`;
    } else if (!item.train_number || !item.service_date) {
      message = 'Add a train number and service date to enable live status.';
    } else if (!error) {
      message = 'Waiting for the first live status check.';
    }
    return `<div class="amtrak-live-status"><span class="muted">${message}</span>${error}</div>`;
  }

  const cancelled = !!status.cancelled;
  const arrived = amtrakArrivalConfirmed(status);
  const storedDelay = status.delay_minutes == null ? null : Number(status.delay_minutes);
  const delay = storedDelay !== null && Number.isFinite(storedDelay) ? storedDelay : null;
  const arrival = status.arrival || {};
  const hasDestinationEstimate = !!(
    arrival.time || arrival.status || arrival.message
  );
  const arrivalText = `${arrival.status || ''} ${arrival.message || ''}`.toLowerCase();
  const arrivalReportsLate = /late|delay/.test(arrivalText);
  const destinationOnTime = !arrived && !arrivalReportsLate && (
    (arrivalText.includes('on time') && (delay === null || delay <= 0))
    || (hasDestinationEstimate && delay === 0)
  );
  const delayed = !cancelled && !arrived && !destinationOnTime
    && (status.status === 'Delayed' || arrivalReportsLate || (delay !== null && delay > 0));
  const badgeClass = cancelled ? 'bad' : delayed ? 'warn' : arrived ? 'done' : 'active';
  const destinationName = status.destination?.name || 'destination';
  let statusLabel = status.status || 'Status unavailable';
  if (cancelled) statusLabel = 'Cancelled';
  else if (arrived) statusLabel = 'Arrived';
  else if (destinationOnTime) statusLabel = `On time to ${destinationName}`;
  else if (delayed && delay !== null) statusLabel = `Delayed · ${delay} min late`;
  const summaryDelay = status.summary_delay_minutes !== undefined
    ? Number(status.summary_delay_minutes) : amtrakSummaryDelay(status.summary);
  const sameSummaryAndArrivalDelay = summaryDelay !== null
    && delay !== null && summaryDelay === delay;
  const summaryNote = summaryDelay > 0 && destinationOnTime
    ? `There was a ${summaryDelay}-minute delay, but we are back on schedule.`
    : summaryDelay < 0 && destinationOnTime
      ? `The train is ${Math.abs(summaryDelay)} minutes early and remains on schedule.`
      : sameSummaryAndArrivalDelay
        ? ''
        : summaryDelay === null
          ? (status.summary ? `Run summary: ${status.summary}` : '')
          : `Run summary: ${Math.abs(summaryDelay)} min ${summaryDelay < 0 ? 'early' : 'late'}${status.current_location ? ` at ${status.current_location}` : ''}.`;
  const checked = status.checked_at ? `checked ${relative(status.checked_at, nowIso)}`
    : 'status time unknown';
  const current = status.current_location
    ? `<span>${status.current_location_source === 'stop_times' ? 'Last confirmed stop' : 'Last reported at'}
      <strong>${esc(status.current_location)}</strong></span>` : '';
  const route = status.route ? `<span>${esc(status.route)}</span>` : '';
  const events = `${amtrakEventHtml('Departure', status.departure, delayed)}${amtrakEventHtml('Arrival', status.arrival, delayed)}`;
  const error = item.amtrak_status_error
    ? `<span class="card-error">${esc(item.amtrak_status_error)}</span>` : '';
  return `<div class="amtrak-live-status">
    <div class="amtrak-status-head">
      <span class="badge ${badgeClass}">${esc(statusLabel || 'Status unavailable')}</span>
      ${route}${current}
      <span class="muted">${esc(checked)}</span>
    </div>
    ${summaryNote ? `<p class="amtrak-summary">${esc(summaryNote)}</p>` : ''}
    <div class="amtrak-events">${events}</div>
    ${error}
    <span class="amtrak-attribution">Live status via <a href="https://api.sh/amtrak-api" target="_blank" rel="noopener noreferrer">API.SH</a></span>
  </div>`;
}

function flightPunctuality(data, prefix) {
  const scheduled = data[`scheduled_${prefix}`];
  const current = data[`actual_${prefix}`] || data[`estimated_${prefix}`]
    || data[`actual_${prefix === 'out' ? 'off' : 'on'}`]
    || data[`estimated_${prefix === 'out' ? 'off' : 'on'}`] || scheduled;
  if (!scheduled || !current || data.cancelled || data.diverted) return '';
  const difference = minsBetween(current, scheduled);
  if (difference >= 2) return `Delayed ${difference} min`;
  if (difference <= -2) return `Early ${Math.abs(difference)} min`;
  return 'On time';
}

function flightItineraryHtml(flight, nowIso) {
  if (!flight) return '<div class="item-summary"><span class="muted">Live flight status unavailable.</span></div>';
  const data = flight.data || {};
  const origin = data.origin || {};
  const destination = data.destination || {};
  const status = data.status || (flight.error ? 'Status unavailable' : 'Scheduled');
  const departure = endpointHtml('Departure', origin, data, 'out', nowIso);
  const arrival = endpointHtml('Arrival', destination, data, 'in', nowIso);
  const departurePunctuality = flightPunctuality(data, 'out');
  const arrivalPunctuality = flightPunctuality(data, 'in');
  const punctuality = [
    departurePunctuality && `Departure ${departurePunctuality}`,
    arrivalPunctuality && `Arrival ${arrivalPunctuality}`,
  ].filter(Boolean).join(' · ');
  const isDelayed = departurePunctuality.startsWith('Delayed')
    || arrivalPunctuality.startsWith('Delayed');
  const statusBadge = `<span class="badge ${statusClass(status)}">${esc(status)}</span>`;
  const punctualityBadge = punctuality
    ? `<span class="badge ${isDelayed ? 'warn' : 'done'}">${esc(punctuality)}</span>`
    : '';
  const divertedBadge = flight.diverted
    ? `<span class="badge bad">Diverted${destination.iata ? ` to ${esc(destination.iata)}` : ''}</span>`
    : '';
  const progress = (typeof data.progress_percent === 'number'
    && data.progress_percent > 0 && data.progress_percent < 100)
    ? `<div class="progress"><div style="width:${Math.min(100, data.progress_percent)}%"></div></div>` : '';
  const updated = flight.last_fetched ? relative(flight.last_fetched, nowIso) : 'not yet';
  const metadata = [
    data.aircraft_type,
    data.registration,
    data.source ? `source: ${data.source}` : '',
    `updated ${updated}`,
  ].filter(Boolean).map((value) => `<span>${esc(value)}</span>`).join('');
  const ccHtml = flight.cc ? `<div class="card-cc">CC: ${esc(flight.cc)}</div>` : '';
  return `<div class="flight-itinerary-status">${statusBadge}${punctualityBadge}${divertedBadge}</div>
    <div class="times flight-itinerary-times">${departure}${arrival}</div>
    ${progress}
    ${flight.error ? `<p class="card-error">${esc(flight.error)}</p>` : ''}
    ${ccHtml}
    <div class="card-foot itinerary-flight-foot">
      ${metadata}
      <span class="spacer"></span>
      <button type="button" data-action="edit-flight">Edit flight</button>
      <button type="button" data-action="refresh">Refresh</button>
      <button type="button" class="danger" data-action="delete-flight">Stop tracking</button>
    </div>
    ${flightEditFormHtml(flight)}`;
}

function itemFieldMarkup(field, values = {}) {
  const [name, label, type, required] = field;
  const value = values[name] || '';
  const safeValue = esc(value);
  if (name === 'flight_date') {
    return `<label class="field item-field">${esc(label)}
      <input type="date" name="${esc(name)}" value="${safeValue}" ${required ? 'required' : ''}>
    </label>`;
  }
  if (name === 'depart_from' || name === 'arrive_at') {
    const resultsId = `station-results-${++stationFieldCounter}`;
    return `<label class="field item-field station-field">${esc(label)}
      <input type="text" name="${esc(name)}" value="${safeValue}" autocomplete="off"
        data-station-search aria-autocomplete="list" aria-expanded="false"
        aria-controls="${resultsId}" ${required ? 'required' : ''}>
      <input type="hidden" name="${esc(name)}_id" value="${esc(values[`${name}_id`] || '')}" data-station-id>
      <div class="station-suggestions hidden" id="${resultsId}" role="listbox"></div>
    </label>`;
  }
  if (type === 'textarea') {
    return `<label class="field item-field item-field-wide">${esc(label)}
      <textarea name="${esc(name)}" rows="2">${safeValue}</textarea>
    </label>`;
  }
  return `<label class="field item-field">${esc(label)}
    <input type="${esc(type)}" name="${esc(name)}" value="${safeValue}" ${required ? 'required' : ''}>
  </label>`;
}

function itemFormHtml(tripId, item = null) {
  const selectedType = item ? canonicalItemType(item.type) : '';
  const options = Object.entries(ITEM_TYPES).map(([type, config]) =>
    `<option value="${type}" ${selectedType === type ? 'selected' : ''}>${esc(config.label)}</option>`
  ).join('');
  const itemClass = item && item.type === 'flight' ? 'flight-item-form' : '';
  return `<form class="item-form hidden ${itemClass}" data-trip-id="${esc(tripId)}" ${item ? `data-item-id="${esc(item.id)}" data-values="${esc(JSON.stringify(item))}"` : ''}>
    <div class="item-form-grid">
      <label class="field item-field">Item type
        <select name="type">${options}</select>
      </label>
      <div class="item-fields"></div>
    </div>
    <div class="form-actions">
      <button type="submit" class="primary">${item ? 'Save item' : 'Add item'}</button>
      <button type="button" data-action="cancel-form">Cancel</button>
    </div>
  </form>`;
}

function tripEditForm(trip) {
  return `<form class="trip-edit-form hidden" data-trip-id="${esc(trip.id)}">
    <div class="trip-edit-grid">
      <label class="field">Trip name<input name="name" value="${esc(trip.name)}" required maxlength="120"></label>
      <label class="field">Destination<input name="destination" value="${esc(trip.destination)}"></label>
      <label class="field">From<input type="date" name="start_date" value="${esc(trip.start_date)}"></label>
      <label class="field">To<input type="date" name="end_date" value="${esc(trip.end_date)}"></label>
      <label class="field trip-notes">Notes<textarea name="notes" rows="2">${esc(trip.notes)}</textarea></label>
    </div>
    <div class="form-actions">
      <button type="submit" class="primary">Save trip</button>
      <button type="button" data-action="cancel-form">Cancel</button>
    </div>
  </form>`;
}

function tripHtml(trip, linkedFlights, nowIso, trips) {
  const dates = [trip.start_date, trip.end_date].filter(Boolean).join(' – ');
  const items = [...(trip.items || [])].sort((a, b) =>
    (a.start_at || a.departure_at || a.check_in || a.reservation_at || '').localeCompare(
      b.start_at || b.departure_at || b.check_in || b.reservation_at || ''
    )
  );
  const itemHtml = items.map((item) => {
    const type = ITEM_TYPES[canonicalItemType(item.type)] || ITEM_TYPES.other;
    const linkedFlight = item.type === 'flight'
      ? linkedFlights.find((flight) => flight.id === item.linked_flight_id)
      : null;
    const flightClass = linkedFlight ? ' flight-card' : '';
    const flightId = linkedFlight ? ` data-id="${esc(linkedFlight.id)}"` : '';
    return `<article class="itinerary-item${flightClass}"${flightId}>
      <div class="item-type"><span aria-hidden="true">${type.icon}</span> ${esc(type.label)} <span aria-hidden="true">${type.icon}</span></div>
      <div class="item-content">
        <h3>${esc(item.name || type.label)}</h3>
        ${item.type === 'flight'
          ? flightItineraryHtml(linkedFlight, nowIso)
          : canonicalItemType(item.type) === 'amtrak'
            ? `${itemSummary(item)}${amtrakStatusHtml(item, nowIso)}`
            : itemSummary(item)}
        ${item.type === 'flight' ? '' : item.notes ? `<p class="item-notes">${esc(item.notes)}</p>` : ''}
        ${item.url ? `<a class="item-link" href="${esc(item.url)}" target="_blank" rel="noopener noreferrer">Open booking / details ↗</a>` : ''}
      </div>
      <div class="item-actions">
        <button type="button" data-action="edit-item">Edit</button>
        <button type="button" class="danger" data-action="delete-item">Remove</button>
      </div>
      ${itemFormHtml(trip.id, item)}
    </article>`;
  }).join('');
  const representedFlightIds = new Set(
    items
      .filter((item) => item.type === 'flight' && item.linked_flight_id)
      .map((item) => item.linked_flight_id)
  );
  const otherTrackedFlights = linkedFlights.filter(
    (flight) => !representedFlightIds.has(flight.id)
  );
  const otherFlightsHtml = otherTrackedFlights.length
    ? `<section class="trip-flights">
        <h3>Other tracked flights <span>${otherTrackedFlights.length}</span></h3>
        <div class="trip-flight-list">${otherTrackedFlights
          .map((flight) => flightCardHtml(flight, nowIso, trips)).join('')}</div>
      </section>`
    : '';
  return `<article class="trip-card" data-trip-id="${esc(trip.id)}">
    <header class="trip-head">
      <div>
        <p class="eyebrow">${dates ? esc(dates) : 'Dates not set'}</p>
        <h2>${esc(trip.name)}</h2>
        ${trip.destination ? `<p class="trip-destination">${esc(trip.destination)}</p>` : ''}
      </div>
      <div class="trip-actions">
        <button type="button" data-action="add-item">Add itinerary item</button>
        <button type="button" data-action="edit-trip">Edit trip</button>
        <button type="button" class="danger" data-action="delete-trip">Delete trip</button>
      </div>
    </header>
    ${trip.notes ? `<p class="trip-notes-preview">${esc(trip.notes)}</p>` : ''}
    ${tripEditForm(trip)}
    ${itemFormHtml(trip.id)}
    <section class="trip-items">
      <h3>Itinerary <span>${items.length}</span></h3>
      ${items.length ? itemHtml : '<p class="muted">No itinerary items yet.</p>'}
    </section>
    ${otherFlightsHtml}
  </article>`;
}

function setItemFormType(form, type, values = {}) {
  if (type === 'amtrak' && !values.service_date && values.departure_at) {
    values = { ...values, service_date: values.departure_at.slice(0, 10) };
  }
  const config = ITEM_TYPES[type] || ITEM_TYPES.other;
  form.querySelector('.item-fields').innerHTML = config.fields.map((field) =>
    itemFieldMarkup(field, values)
  ).join('');
}

function initializeItemForms(root) {
  root.querySelectorAll('.item-form').forEach((form) => {
    let existing = {};
    try { existing = JSON.parse(form.dataset.values || '{}'); } catch (e) { /* ignore malformed cached markup */ }
    const selector = form.querySelector('[name="type"]');
    setItemFormType(form, selector.value, existing);
    selector.addEventListener('change', () => {
      const values = Object.fromEntries(new FormData(form).entries());
      setItemFormType(form, selector.value, values);
    });
  });
}

function renderFlights(data, trips) {
  const container = el('unassigned-flights');
  const empty = el('flights-empty');
  const flights = data.flights || [];
  const unassigned = flights.filter((flight) => !flight.trip_id);
  container.innerHTML = unassigned.map((flight) => flightCardHtml(flight, data.now, trips)).join('');
  empty.classList.toggle('hidden', unassigned.length > 0);
  return flights;
}

function renderTrips(trips, archivedTrips, flights, nowIso) {
  const container = el('trips');
  const archiveContainer = el('archived-trips');
  const activeEmpty = el('trips-empty');
  const archiveEmpty = el('archive-empty');
  const renderTrip = (trip) => tripHtml(
    trip,
    flights.filter((flight) => flight.trip_id === trip.id),
    nowIso,
    trips
  );
  container.innerHTML = trips.map(renderTrip).join('');
  archiveContainer.innerHTML = archivedTrips.map(renderTrip).join('');
  activeEmpty.classList.toggle('hidden', trips.length > 0);
  archiveEmpty.classList.toggle('hidden', archivedTrips.length > 0);
  initializeItemForms(container);
  initializeItemForms(archiveContainer);
}

function setTripView(view) {
  const active = view === 'active';
  el('trips-panel').classList.toggle('hidden', !active);
  el('archive-panel').classList.toggle('hidden', active);
  const activeTab = el('active-trips-tab');
  const archiveTab = el('archived-trips-tab');
  activeTab.classList.toggle('active', active);
  archiveTab.classList.toggle('active', !active);
  activeTab.setAttribute('aria-selected', String(active));
  archiveTab.setAttribute('aria-selected', String(!active));
}

function onTripTabClick(event) {
  const tab = event.target.closest('[data-trip-view]');
  if (!tab) return;
  setTripView(tab.dataset.tripView);
}

function renderStatus(data) {
  const banner = el('banner');
  if (!data.aero_configured) {
    banner.className = 'banner error';
    banner.textContent = 'AeroAPI key is not configured. Add AEROAPI_KEY to .env to fetch live status.';
    banner.classList.remove('hidden');
  } else if (data.aero_calls_today >= data.aero_max_daily) {
    banner.className = 'banner error';
    banner.textContent = `Daily AeroAPI call limit reached (${data.aero_calls_today}/${data.aero_max_daily}). Refreshing resumes tomorrow.`;
    banner.classList.remove('hidden');
  } else {
    banner.classList.add('hidden');
  }
  el('usage').textContent = data.aero_configured
    ? `AeroAPI calls today: ${data.aero_calls_today}/${data.aero_max_daily}`
    : 'AeroAPI not configured';
  const alertsEl = el('alerts');
  const testBtn = el('test-email');
  if (data.alerts_enabled && data.alerts_to) {
    alertsEl.textContent = `Alerts → ${data.alerts_to}`;
    testBtn.classList.remove('hidden');
  } else if (data.alerts_enabled) {
    alertsEl.textContent = 'Alerts: no recipient set';
    testBtn.classList.add('hidden');
  } else {
    alertsEl.textContent = 'Alerts disabled';
    testBtn.classList.add('hidden');
  }
}

async function fetchFlights() {
  try {
    const [flightRes, tripRes] = await Promise.all([
      fetch('/api/flights', { headers: { Accept: 'application/json' } }),
      fetch('/api/trips', { headers: { Accept: 'application/json' } }),
    ]);
    if (flightRes.status === 401 || tripRes.status === 401) {
      window.location = '/login';
      return;
    }
    if (!flightRes.ok || !tripRes.ok) return;
    const flightData = await flightRes.json();
    const tripData = await tripRes.json();
    // Keep an open edit form intact while the background poll runs.
    if (document.querySelector('#trips .item-form:not(.hidden), #trips .trip-edit-form:not(.hidden), #archived-trips .item-form:not(.hidden), #archived-trips .trip-edit-form:not(.hidden), .flight-edit-form:not(.hidden), [data-station-search]:focus')) {
      renderStatus(flightData);
      return;
    }
    const activeTrips = tripData.trips || [];
    const archivedTrips = tripData.archived_trips || [];
    const flights = renderFlights(flightData, activeTrips);
    renderTrips(activeTrips, archivedTrips, flights, flightData.now);
    renderStatus(flightData);
  } catch (e) {
    // Keep the last good render on transient network errors.
  }
}

function showMessage(text, ok = false) {
  const message = el('message');
  message.textContent = text;
  message.className = `message ${ok ? 'ok' : 'error'}`;
  message.classList.remove('hidden');
  clearTimeout(message._timer);
  message._timer = setTimeout(() => message.classList.add('hidden'), 5000);
}

function renderStationOptions(input, stations, emptyMessage = 'No matches. You can keep this as a manual entry.') {
  const results = document.getElementById(input.getAttribute('aria-controls'));
  if (!results) return;
  results._stations = stations;
  if (stations.length) {
    results.innerHTML = stations.map((station, index) =>
      `<button type="button" class="station-option" role="option" data-station-index="${index}">
        <strong>${esc(station.name)}</strong>
        <span>${esc([station.region, station.country].filter(Boolean).join(', '))}</span>
      </button>`
    ).join('');
  } else {
    results.innerHTML = `<div class="station-no-results" role="option">${esc(emptyMessage)}</div>`;
  }
  results.classList.remove('hidden');
  input.setAttribute('aria-expanded', 'true');
}

function closeStationOptions(input) {
  const results = document.getElementById(input.getAttribute('aria-controls'));
  if (results) {
    results.classList.add('hidden');
    results.innerHTML = '';
    results._stations = [];
  }
  input.setAttribute('aria-expanded', 'false');
}

function onStationInput(event) {
  const input = event.target.closest('[data-station-search]');
  if (!input) return;
  const hiddenId = input.parentElement.querySelector('[data-station-id]');
  if (hiddenId) hiddenId.value = '';
  clearTimeout(input._stationTimer);
  const query = input.value.trim();
  if (document.body.dataset.stationSearch !== 'true' || query.length < 2) {
    closeStationOptions(input);
    return;
  }
  input._stationTimer = setTimeout(async () => {
    const results = document.getElementById(input.getAttribute('aria-controls'));
    if (results) {
      results.innerHTML = '<div class="station-no-results" role="status">Searching stations…</div>';
      results.classList.remove('hidden');
      input.setAttribute('aria-expanded', 'true');
    }
    try {
      const response = await fetch(`/api/stations/search?q=${encodeURIComponent(query)}`);
      if (input.value.trim() !== query) return;
      const data = await response.json().catch(() => ({}));
      if (!response.ok) {
        renderStationOptions(input, [], 'Station search is temporarily unavailable. You can enter the station manually.');
        return;
      }
      renderStationOptions(input, data.stations || []);
    } catch (e) {
      if (input.value.trim() === query) {
        renderStationOptions(input, [], 'Station search is temporarily unavailable. You can enter the station manually.');
      }
    }
  }, 300);
}

function onStationKeydown(event) {
  const option = event.target.closest('.station-option');
  const input = event.target.closest('[data-station-search]')
    || (option && option.closest('.station-field').querySelector('[data-station-search]'));
  if (!input) return;
  const results = document.getElementById(input.getAttribute('aria-controls'));
  if (event.key === 'Escape') {
    closeStationOptions(input);
    input.focus();
    return;
  }
  if (!results || results.classList.contains('hidden')) return;
  const options = [...results.querySelectorAll('.station-option')];
  if (!options.length) return;
  if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    event.preventDefault();
    const currentIndex = options.indexOf(option);
    const nextIndex = event.key === 'ArrowDown'
      ? Math.min(currentIndex + 1, options.length - 1)
      : Math.max(currentIndex < 0 ? options.length - 1 : currentIndex - 1, 0);
    options[nextIndex].focus();
  } else if (event.key === 'Enter' && option) {
    event.preventDefault();
    chooseStationOption(option);
  }
}

function chooseStationOption(option) {
  const results = option.closest('.station-suggestions');
  const station = results && results._stations[Number(option.dataset.stationIndex)];
  const field = option.closest('.station-field');
  const input = field && field.querySelector('[data-station-search]');
  const hiddenId = field && field.querySelector('[data-station-id]');
  if (!station || !input) return;
  input.value = station.label;
  if (hiddenId) hiddenId.value = station.id || '';
  closeStationOptions(input);
  input.focus();
}

async function requestJson(url, options = {}) {
  const response = await fetch(url, {
    ...options,
    headers: { ...(options.body ? { 'Content-Type': 'application/json' } : {}), ...(options.headers || {}) },
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(body.error || 'The request could not be completed');
  return body;
}

function formPayload(form) {
  return Object.fromEntries(new FormData(form).entries());
}

async function onSubmit(event) {
  const form = event.target;
  if (!form.matches('#trip-form, .trip-edit-form, .item-form, .flight-edit-form')) return;
  event.preventDefault();
  if (form.dataset.submitting === 'true') return;
  form.dataset.submitting = 'true';
  const submitButton = form.querySelector('[type="submit"]');
  if (submitButton) submitButton.disabled = true;
  const payload = formPayload(form);
  try {
    if (form.id === 'trip-form') {
      await requestJson('/api/trips', { method: 'POST', body: JSON.stringify(payload) });
      form.reset();
      showMessage('Trip created.', true);
    } else if (form.matches('.trip-edit-form')) {
      await requestJson(`/api/trips/${form.dataset.tripId}`, {
        method: 'PATCH', body: JSON.stringify(payload),
      });
      form.classList.add('hidden');
      showMessage('Trip updated.', true);
    } else if (form.matches('.flight-edit-form')) {
      await requestJson(`/api/flights/${form.dataset.flightId}`, {
        method: 'PATCH', body: JSON.stringify(payload),
      });
      form.classList.add('hidden');
      showMessage('Flight updated. Its status will refresh shortly.', true);
    } else {
      const itemId = form.dataset.itemId;
      const url = `/api/trips/${form.dataset.tripId}/items${itemId ? `/${itemId}` : ''}`;
      const result = await requestJson(url, { method: itemId ? 'PUT' : 'POST', body: JSON.stringify(payload) });
      form.classList.add('hidden');
      showMessage(
        itemId ? 'Itinerary item updated.'
          : payload.type === 'flight'
            ? `Flight ${result.item.flight_number} added to this trip.`
            : 'Itinerary item added.',
        true
      );
    }
    await fetchFlights();
  } catch (error) {
    showMessage(error.message);
  } finally {
    delete form.dataset.submitting;
    if (submitButton) submitButton.disabled = false;
  }
}

async function onClick(event) {
  const stationOption = event.target.closest('.station-option');
  if (stationOption) {
    chooseStationOption(stationOption);
    return;
  }
  const button = event.target.closest('button[data-action]');
  if (!button) return;
  const action = button.dataset.action;
  const trip = button.closest('.trip-card');
  const item = button.closest('.itinerary-item');
  try {
    if (action === 'add-item' && trip) {
      const form = trip.querySelector(':scope > .item-form');
      form.classList.remove('hidden');
      form.querySelector('[name="type"]').focus();
    } else if (action === 'edit-trip' && trip) {
      trip.querySelector('.trip-edit-form').classList.remove('hidden');
    } else if (action === 'edit-flight') {
      const card = button.closest('.flight-card');
      card.querySelector('.flight-edit-form').classList.remove('hidden');
    } else if (action === 'edit-item' && item) {
      item.querySelector('.item-form').classList.remove('hidden');
    } else if (action === 'cancel-form') {
      button.closest('form').classList.add('hidden');
    } else if (action === 'delete-item' && item) {
      if (!window.confirm('Remove this itinerary item?')) return;
      await requestJson(`/api/trips/${trip.dataset.tripId}/items/${item.querySelector('.item-form').dataset.itemId}`, {
        method: 'DELETE',
      });
      await fetchFlights();
    } else if (action === 'delete-trip' && trip) {
      if (!window.confirm('Delete this trip and its itinerary items? Live flights will be kept and become unassigned.')) return;
      await requestJson(`/api/trips/${trip.dataset.tripId}`, { method: 'DELETE' });
      showMessage('Trip deleted. Any live flights are now unassigned.', true);
      await fetchFlights();
    } else if (action === 'refresh' || action === 'delete-flight') {
      const card = button.closest('.flight-card');
      if (action === 'delete-flight' && !window.confirm('Stop tracking and remove this flight?')) return;
      await requestJson(
        `/api/flights/${card.dataset.id}${action === 'refresh' ? '/refresh' : ''}`,
        { method: action === 'refresh' ? 'POST' : 'DELETE' }
      );
      if (action === 'refresh') showMessage('Refresh requested.', true);
      await fetchFlights();
    }
  } catch (error) {
    showMessage(error.message);
  }
}

async function onChange(event) {
  const select = event.target.closest('select[data-action="assign-flight"]');
  if (!select) return;
  select.disabled = true;
  try {
    await requestJson(`/api/flights/${select.dataset.flightId}/trip`, {
      method: 'POST',
      body: JSON.stringify({ trip_id: select.value }),
    });
    showMessage(select.value ? 'Flight added to trip.' : 'Flight unassigned.', true);
    await fetchFlights();
  } catch (error) {
    showMessage(error.message);
    select.disabled = false;
  }
}

async function sendTestEmail() {
  const button = el('test-email');
  button.disabled = true;
  try {
    const body = await requestJson('/api/test-email', { method: 'POST' });
    showMessage(`Test email sent to ${body.to}`, true);
  } catch (error) {
    showMessage(error.message);
  } finally {
    button.disabled = false;
  }
}

document.addEventListener('DOMContentLoaded', () => {
  el('trip-form').addEventListener('submit', onSubmit);
  document.querySelector('.trip-tabs').addEventListener('click', onTripTabClick);
  el('trips').addEventListener('submit', onSubmit);
  el('archived-trips').addEventListener('submit', onSubmit);
  el('trips').addEventListener('click', onClick);
  el('archived-trips').addEventListener('click', onClick);
  el('trips').addEventListener('input', onStationInput);
  el('trips').addEventListener('keydown', onStationKeydown);
  el('archived-trips').addEventListener('input', onStationInput);
  el('archived-trips').addEventListener('keydown', onStationKeydown);
  el('unassigned-flights').addEventListener('click', onClick);
  el('trips').addEventListener('change', onChange);
  el('unassigned-flights').addEventListener('change', onChange);
  el('test-email').addEventListener('click', sendTestEmail);
  fetchFlights();
  setInterval(fetchFlights, POLL_MS);
  document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') fetchFlights();
  });
});
