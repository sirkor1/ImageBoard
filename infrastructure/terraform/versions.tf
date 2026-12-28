terraform {
  required_version = "= 1.12.2"
  required_providers {
    ovh = {
      source  = "ovh/ovh"
      version = "= 2.27.0"
    }
  }
}
provider "ovh" {
  endpoint = "ovh-eu"
}
