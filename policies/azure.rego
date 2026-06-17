package iac.azure.violation

deny contains msg if {
    r := input.resources[_]
    r.type == "azurerm_storage_account"
    r.attributes.allow_blob_public_access == true
    msg := sprintf("Storage '%s' allows public blob access", [r.name])
}

deny contains msg if {
    r := input.resources[_]
    r.type == "azurerm_storage_account"
    r.attributes.enable_https_traffic_only != true
    msg := sprintf("Storage '%s' must enforce HTTPS", [r.name])
}

deny contains msg if {
    r := input.resources[_]
    r.type == "azurerm_network_security_rule"
    r.direction == "Inbound"
    r.source_address_prefix == "*"
    r.destination_port_range == "22"
    msg := sprintf("NSG '%s' allows SSH from any", [r.name])
}

deny contains msg if {
    r := input.resources[_]
    r.type == "azurerm_kubernetes_cluster"
    r.rbac_enabled != true
    msg := sprintf("AKS '%s' must have RBAC", [r.name])
}
