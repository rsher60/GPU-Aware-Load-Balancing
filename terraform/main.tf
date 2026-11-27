terraform {
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
}

variable "project_id" { 
	type = string
}
variable "region"     {
	 type = string
	 default = "us-central1" 
}
variable "zone"       {
	 type = string
	 default = "us-central1-a"
}

provider "google" {
  project = var.project_id
  region  = var.region
}

resource "google_container_cluster" "gpu_demo" {
  name     = "gpu-lb-demo"
  location = var.zone

  remove_default_node_pool = true
  initial_node_count       = 1
  deletion_protection      = false
}

resource "google_container_node_pool" "cpu_pool" {
  name       = "cpu-pool"
  location   = var.zone
  cluster    = google_container_cluster.gpu_demo.name
  node_count = 1

  node_config {
    machine_type = "e2-standard-2"
    spot         = true
    oauth_scopes = ["https://www.googleapis.com/auth/cloud-platform"]
  }
}

resource "google_container_node_pool" "l4_pool" {
  name     = "l4-spot-pool"
  location = var.zone
  cluster  = google_container_cluster.gpu_demo.name

  autoscaling {
    min_node_count = 0
    max_node_count = 1
  }

  node_config {
    machine_type = "g2-standard-4"
    spot         = true
    disk_size_gb = 60

    labels = {
      "gpu-tier" = "l4"
    }

    guest_accelerator {
      type  = "nvidia-l4"
      count = 1
      gpu_driver_installation_config {
        gpu_driver_version = "DEFAULT"
      }
    }

    taint {
      key    = "nvidia.com/gpu"
      value  = "present"
      effect = "NO_SCHEDULE"
    }

    oauth_scopes = ["https://www.googleapis.com/auth/cloud-platform"]
  }
}

resource "google_container_node_pool" "t4_pool" {
  name     = "t4-spot-pool"
  location = var.zone
  cluster  = google_container_cluster.gpu_demo.name

  autoscaling {
    min_node_count = 0
    max_node_count = 1
  }

  node_config {
    machine_type = "n1-standard-4"
    spot         = true
    disk_size_gb = 60

    labels = {
      "gpu-tier" = "t4"
    }

    guest_accelerator {
      type  = "nvidia-tesla-t4"
      count = 1
      gpu_driver_installation_config {
        gpu_driver_version = "DEFAULT"
      }
    }

    taint {
      key    = "nvidia.com/gpu"
      value  = "present"
      effect = "NO_SCHEDULE"
    }

    oauth_scopes = ["https://www.googleapis.com/auth/cloud-platform"]
  }
}
