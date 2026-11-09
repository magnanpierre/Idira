"""Unit tests for the control function. AWS is stubbed; nothing is called.

    python -m unittest apps/control/test_handler.py
"""

import importlib
import json
import os
import sys
import unittest
from unittest import mock

os.environ.update(PROJECT="medcare-week", AWS_DEFAULT_REGION="us-east-1")
sys.path.insert(0, os.path.dirname(__file__))

# The tests stub every AWS call, so boto3 itself is optional here.
try:
    import boto3  # noqa: F401
except ImportError:
    sys.modules["boto3"] = mock.MagicMock()


def instance(iid, role, state):
    return {"InstanceId": iid, "State": {"Name": state}, "InstanceType": "t3a.large",
            "Tags": [{"Key": "Role", "Value": role}]}


class ControlTests(unittest.TestCase):
    def setUp(self):
        with mock.patch("boto3.client"):
            self.h = importlib.reload(importlib.import_module("handler"))
        self.h.ec2 = mock.Mock()
        self.set_hosts(instance("i-linux", "linux", "stopped"),
                       instance("i-conn", "connector", "stopped"))

    def set_hosts(self, *instances):
        paginator = mock.Mock()
        paginator.paginate.return_value = [{"Reservations": [{"Instances": list(instances)}]}]
        self.h.ec2.get_paginator.return_value = paginator

    def test_hosts_are_found_by_project_and_env_stack_tags(self):
        self.h.hosts()
        filters = self.h.ec2.get_paginator.return_value.paginate.call_args.kwargs["Filters"]
        self.assertIn({"Name": "tag:Project", "Values": ["medcare-week"]}, filters)
        self.assertIn({"Name": "tag:Stack", "Values": ["env"]}, filters)

    def test_start_includes_connector_by_default(self):
        self.h.handler({"action": "start"}, None)
        self.h.ec2.start_instances.assert_called_once_with(InstanceIds=["i-linux", "i-conn"])

    def test_start_can_leave_connector_off(self):
        self.h.handler({"action": "start", "connector": False}, None)
        self.h.ec2.start_instances.assert_called_once_with(InstanceIds=["i-linux"])

    def test_start_skips_hosts_already_running(self):
        self.set_hosts(instance("i-linux", "linux", "running"), instance("i-conn", "connector", "stopped"))
        self.h.handler({"action": "start"}, None)
        self.h.ec2.start_instances.assert_called_once_with(InstanceIds=["i-conn"])

    def test_stop_stops_only_running_hosts(self):
        self.set_hosts(instance("i-linux", "linux", "running"), instance("i-conn", "connector", "stopped"))
        self.h.handler({"action": "stop"}, None)  # the nightly schedule's event
        self.h.ec2.stop_instances.assert_called_once_with(InstanceIds=["i-linux"])

    def test_stop_with_nothing_running_calls_nothing(self):
        self.h.handler({"action": "stop"}, None)
        self.h.ec2.stop_instances.assert_not_called()

    def test_deployments_are_not_a_control_action(self):
        with self.assertRaises(ValueError):
            self.h.handler({"action": "unpack"}, None)

    def test_unknown_action_over_api_is_400_not_a_crash(self):
        r = self.h.handler({"routeKey": "POST /explode", "body": "{}"}, None)
        self.assertEqual(r["statusCode"], 400)

    def test_api_status_returns_hosts(self):
        r = self.h.handler({"routeKey": "GET /status"}, None)
        self.assertEqual(set(json.loads(r["body"])["hosts"]), {"linux", "connector"})

    def test_auth_config_reports_unconfigured_without_client_id(self):
        self.h.CLIENT_ID = ""
        r = self.h.handler({"routeKey": "GET /auth/config"}, None)
        self.assertEqual(json.loads(r["body"]), {"configured": False})


if __name__ == "__main__":
    unittest.main()
