# Throwaway root for the pg backend acceptance tests T1-T4 (architecture
# AD-4/AD-16). It creates no infrastructure; it targets only the
# tfstate_acceptance database. Connection settings come from PG_CONN_STR.
terraform {
  backend "pg" {}
}

variable "revision" {
  type    = string
  default = "0"
}

variable "hold_seconds" {
  type    = number
  default = 0
}

resource "terraform_data" "probe" {
  triggers_replace = var.revision

  provisioner "local-exec" {
    command = "sleep ${var.hold_seconds}"
  }
}
