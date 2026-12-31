const { autoAssignActions } = require('@masthead-data/dataform-package')

const RESERVATION_CONFIG = [
  {
    reservation: 'none',
    actions: [
      'httparchive.blink_features.usage',
      'httparchive.reports.html_elements_popularity',
      'httparchive.sample_data.pages_10k',
      'httparchive.wappalyzer.tech_detections',
      'httparchive.reports.tech_report_landscape'
    ]
  },
  {
    reservation: 'projects/httparchive/locations/US/reservations/pipeline',
    actions: [
      'httparchive.f1.requests_latest'
    ]
  }
]

autoAssignActions(RESERVATION_CONFIG)
