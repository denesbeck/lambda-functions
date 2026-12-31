import boto3
import json
import logging
import os
import time

# Initialize the Lambda client
lambda_client = boto3.client('lambda')

# Configure structured JSON logging
logger = logging.getLogger()
logger.setLevel(logging.INFO)

KEEP_VERSIONS = 10


def log(level, message, **extra):
    """Output a structured JSON log entry."""
    entry = {"timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "level": level, "message": message, **extra}
    print(json.dumps(entry))


def get_managed_layer_names():
    """Read the allowlist of layers this function may prune from MANAGED_LAYER_NAMES."""
    raw = os.environ.get('MANAGED_LAYER_NAMES', '')
    return [name.strip() for name in raw.split(',') if name.strip()]


def get_all_layer_versions(layer_name):
    """List all versions of a Lambda layer, handling pagination."""
    versions = []
    response = lambda_client.list_layer_versions(LayerName=layer_name)
    versions.extend(response.get('LayerVersions', []))
    while 'NextMarker' in response:
        response = lambda_client.list_layer_versions(
            LayerName=layer_name, Marker=response['NextMarker']
        )
        versions.extend(response.get('LayerVersions', []))
    return versions


def get_in_use_layer_version_arns():
    """Layer version ARNs referenced by any function version in this region.

    FunctionVersion='ALL' is required: an alias can point at a published
    function version that pins an older layer than $LATEST does.
    """
    in_use = set()
    paginator = lambda_client.get_paginator('list_functions')
    for page in paginator.paginate(FunctionVersion='ALL'):
        for function in page.get('Functions', []):
            for layer in function.get('Layers', []):
                arn = layer.get('Arn')
                if arn:
                    in_use.add(arn)
    return in_use


def cleanup_lambda_layer_versions(event, context):
    layer_names = get_managed_layer_names()
    if not layer_names:
        log("info", "MANAGED_LAYER_NAMES is empty, nothing to clean up")
        return

    log("info", "Found layers to process", layer_count=len(layer_names))

    # Fail closed: a deleted version can't be attached again on a redeploy or
    # rollback, so an unreadable function list stops the run.
    try:
        in_use_arns = get_in_use_layer_version_arns()
    except Exception as e:
        log("error", "Could not determine in-use layer versions, aborting", error=str(e))
        raise

    log("info", "Collected in-use layer versions", in_use_count=len(in_use_arns))

    total_deleted = 0
    total_skipped = 0
    failed_layers = []

    for layer_name in layer_names:
        try:
            layer_versions = get_all_layer_versions(layer_name)
            layer_versions.sort(key=lambda x: x['Version'], reverse=True)

            candidates = layer_versions[KEEP_VERSIONS:]
            versions_to_delete = [
                v for v in candidates
                if v.get('LayerVersionArn') not in in_use_arns
            ]
            skipped = len(candidates) - len(versions_to_delete)
            total_skipped += skipped

            if skipped:
                log("info", "Kept in-use layer versions past the retention window",
                    layer=layer_name, skipped_count=skipped)

            if versions_to_delete:
                for version in versions_to_delete:
                    lambda_client.delete_layer_version(
                        LayerName=layer_name,
                        VersionNumber=version['Version']
                    )
                    total_deleted += 1

                log("info", "Deleted old layer versions", layer=layer_name,
                    deleted_count=len(versions_to_delete),
                    kept_count=len(layer_versions) - len(versions_to_delete))
            else:
                log("info", "No versions to delete", layer=layer_name,
                    version_count=len(layer_versions))
        except Exception as e:
            failed_layers.append(layer_name)
            log("error", "Error cleaning up layer", layer=layer_name, error=str(e))

    log("info", "Cleanup complete", total_layers=len(layer_names),
        total_deleted=total_deleted, total_skipped=total_skipped,
        failed_layers=failed_layers)

    if failed_layers:
        raise RuntimeError(f"Cleanup failed for layers: {', '.join(failed_layers)}")
