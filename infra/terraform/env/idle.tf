# ---------------------------------------------------------------------------
#  Idle stop: one CloudWatch alarm per host. Average CPU below the threshold
#  for an hour stops that host. The nightly stop lives in ../control, so it
#  survives Pack; this one goes with the hosts it watches.
#
#  Missing data counts as "not breaching", so a stopped host never sits in
#  ALARM and a fresh start does not trip it before data arrives. The alarm's
#  EC2 stop action uses CloudWatch's own service-linked role. $0.10 a month
#  per alarm.
#
#  THE TRADE-OFF: an hour of talking over a slide with the hosts idle will
#  stop them. Raise idle_stop_minutes for a workshop, or set 0 to disable.
# ---------------------------------------------------------------------------

#  NOT THE CONNECTOR. A connector running only the Secrets Rotation Service
#  sits near 0% CPU all the time, so it stopped itself an hour after every
#  start -- and once in ALARM, a minute after the next start (2026-11-04):
#  rotations then hang IN_PROGRESS with nowhere to run. It stops nightly and
#  with `make stop`, like everything else.

locals {
  idle_targets = var.idle_stop_minutes > 0 ? { linux = aws_instance.linux.id } : {}
}

resource "aws_cloudwatch_metric_alarm" "idle_stop" {
  for_each = local.idle_targets

  alarm_name        = "${local.name}-${each.key}-idle-stop"
  alarm_description = "Stops the ${each.key} host after ${var.idle_stop_minutes} minutes below ${var.idle_cpu_percent}% CPU. There is no matching start."

  namespace           = "AWS/EC2"
  metric_name         = "CPUUtilization"
  dimensions          = { InstanceId = each.value }
  statistic           = "Average"
  period              = 300
  evaluation_periods  = ceil(var.idle_stop_minutes / 5)
  threshold           = var.idle_cpu_percent
  comparison_operator = "LessThanThreshold"
  treat_missing_data  = "notBreaching"

  alarm_actions = ["arn:aws:automate:${var.region}:ec2:stop"]
}
