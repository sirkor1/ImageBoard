variable "project_id" {
  type = string
}
variable "bucket" {
  type = string
  validation {
    condition     = can(regex("^[a-z0-9][a-z0-9-]{2,60}[a-z0-9]$", var.bucket))
    error_message = "Некорректное имя бакета."
  }
}
variable "users" {
  type = object({ owner = string, writer = string, recovery = string, rotation = string })
  validation {
    condition     = length(distinct(values(var.users))) == 4 && alltrue([for id in values(var.users) : can(regex("^[0-9]+$", id))])
    error_message = "Нужны четыре разных идентификатора выделенных пользователей."
  }
}

# Закрытый по умолчанию бакет. Публичные ACL и политики не создаются.
resource "ovh_cloud_storage_object_bucket" "backup" {
  service_name  = var.project_id
  name          = var.bucket
  region        = "GRA"
  owner_user_id = var.users.owner
  encryption    = { algorithm = "AES256" }
  lifecycle {
    prevent_destroy = true
  }
}

locals {
  actions = {
    writer   = ["s3:PutObject"]
    recovery = ["s3:GetObject"]
    rotation = ["s3:DeleteObject"]
  }
  arn = "arn:aws:s3:::${ovh_cloud_storage_object_bucket.backup.name}"
}

resource "ovh_cloud_project_user_s3_policy" "backup" {
  for_each     = local.actions
  service_name = var.project_id
  user_id      = var.users[each.key]
  policy = jsonencode({
    Version = "2012-10-17"
    Statement = concat([{
      Effect   = "Allow"
      Action   = each.value
      Resource = ["${local.arn}/postgres/*"]
      }], each.key == "writer" ? [] : [{
      Effect    = "Allow"
      Action    = ["s3:ListBucket"]
      Resource  = [local.arn]
      Condition = { StringLike = { "s3:prefix" = "postgres/*" } }
    }])
  })
}
