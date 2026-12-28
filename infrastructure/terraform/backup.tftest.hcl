mock_provider "ovh" {}

variables {
  project_id = "00000000000000000000000000000000"
  bucket     = "example-backups-synthetic"
  users = {
    owner    = "10001"
    writer   = "10002"
    recovery = "10003"
    rotation = "10004"
  }
}
run "protected" {
  command = plan
  assert {
    condition     = ovh_cloud_storage_object_bucket.backup.region == "GRA" && ovh_cloud_storage_object_bucket.backup.encryption.algorithm == "AES256"
    error_message = "Проверьте регион и шифрование"
  }
  assert {
    condition     = length(ovh_cloud_project_user_s3_policy.backup) == 3 && local.actions.writer == ["s3:PutObject"] && local.actions.recovery == ["s3:GetObject"] && local.actions.rotation == ["s3:DeleteObject"]
    error_message = "Роли копирования не разделены"
  }
}
run "shared_user" {
  command = plan
  variables {
    users = { owner = "10001", writer = "10002", recovery = "10003", rotation = "10002" }
  }
  expect_failures = [var.users]
}
