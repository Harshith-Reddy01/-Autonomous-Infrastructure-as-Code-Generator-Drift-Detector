package iac.gcp.violation

deny contains msg if {
    r := input.resources[_]
    r.type == "google_storage_bucket"
    contains(r.attributes.iam_configuration, "allUsers")
    msg := sprintf("GCS '%s' is public", [r.name])
}

deny contains msg if {
    r := input.resources[_]
    r.type == "google_storage_bucket"
    r.attributes.uniform_bucket_level_access.enabled != true
    msg := sprintf("GCS '%s' should enable UBLA", [r.name])
}

deny contains msg if {
    r := input.resources[_]
    r.type == "google_compute_firewall"
    r.source_ranges[_] == "0.0.0.0/0"
    r.allowed[_].ports[_] == "22"
    msg := sprintf("Firewall '%s' allows SSH from internet", [r.name])
}

deny contains msg if {
    r := input.resources[_]
    r.type == "google_sql_database_instance"
    r.settings.ip_configuration.ipv4_enabled == true
    msg := sprintf("Cloud SQL '%s' is publicly accessible", [r.name])
}
