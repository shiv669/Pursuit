"""Cognito-protected HTTP adapter, deployed separately from workflow commands."""

import os

import boto3

from pursuit_api import handle
from pursuit_commands import CommandProcessor
from pursuit_repository import DynamoDBRepository


def handler(event, context):
    repository = DynamoDBRepository(boto3.client("dynamodb"), os.environ["PURSUIT_TABLE"])
    return handle(event, CommandProcessor(repository))

