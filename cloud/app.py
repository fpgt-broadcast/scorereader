#!/usr/bin/env python3
"""cdk synth / cdk deploy entry point. See README.md."""

import aws_cdk as cdk
from cdk_nag import AwsSolutionsChecks

from stack.nag import acknowledge
from stack.scorebridge_cloud import ScoreBridgeCloud

app = cdk.App()
stack = ScoreBridgeCloud(app, "ScoreBridgeCloud", env=cdk.Environment(
    account=app.node.try_get_context("account"), region=app.node.try_get_context("region") or "us-east-1"),
    description="ScoreBridge Cloud: device link (IoT Core), relay to ScoreReader, accounts and pairing")
cdk.Tags.of(stack).add("project", "scorebridge-cloud")
cdk.Validations.of(app).add_plugins(AwsSolutionsChecks(app))
acknowledge(stack)
app.synth()
