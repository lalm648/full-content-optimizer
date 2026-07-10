"""GraphQL documents for the Shopify Admin API."""

PRODUCT_FIELDS = """
id
handle
title
descriptionHtml
vendor
productType
category { id fullName }
tags
status
createdAt
updatedAt
publishedAt
options { name position values }
seo { title description }
"""

BULK_PRODUCTS_QUERY = """
{
  products {
    edges {
      node {
        %s
        variants {
          edges {
            node {
              id
              sku
              barcode
              price
              compareAtPrice
              position
              inventoryQuantity
              inventoryPolicy
              taxable
              selectedOptions { name value }
            }
          }
        }
        media {
          edges {
            node {
              ... on MediaImage {
                id
                image { url altText width height }
              }
            }
          }
        }
        metafields {
          edges {
            node { id namespace key value type }
          }
        }
      }
    }
  }
}
""" % PRODUCT_FIELDS

BULK_OPERATION_RUN = """
mutation bulkOperationRunQuery($query: String!) {
  bulkOperationRunQuery(query: $query) {
    bulkOperation { id status }
    userErrors { field message }
  }
}
"""

CURRENT_BULK_OPERATION = """
{
  currentBulkOperation(type: QUERY) {
    id
    status
    errorCode
    objectCount
    url
    partialDataUrl
  }
}
"""

BULK_OPERATION_BY_ID = """
query bulkOp($id: ID!) {
  node(id: $id) {
    ... on BulkOperation {
      id status errorCode objectCount url partialDataUrl
    }
  }
}
"""

PRODUCTS_INCREMENTAL = """
query productsUpdatedSince($query: String!, $cursor: String) {
  products(first: 50, query: $query, after: $cursor) {
    pageInfo { hasNextPage endCursor }
    edges {
      node {
        %s
        variants(first: 100) {
          edges {
            node {
              id sku barcode price compareAtPrice position
              inventoryQuantity inventoryPolicy taxable
              selectedOptions { name value }
            }
          }
        }
        media(first: 50) {
          edges {
            node {
              ... on MediaImage { id image { url altText width height } }
            }
          }
        }
      }
    }
  }
}
""" % PRODUCT_FIELDS

PRODUCT_BY_ID = """
query productById($id: ID!) {
  product(id: $id) {
    %s
  }
}
""" % PRODUCT_FIELDS

PRODUCT_BY_HANDLE = """
query productByHandle($handle: String!) {
  productByHandle(handle: $handle) { id handle title }
}
"""

PRODUCT_UPDATE = """
mutation productUpdate($input: ProductInput!) {
  productUpdate(input: $input) {
    product {
      id
      handle
      title
      descriptionHtml
      productType
      tags
      seo { title description }
    }
    userErrors { field message }
  }
}
"""

MEDIA_UPDATE = """
mutation productUpdateMedia($productId: ID!, $media: [UpdateMediaInput!]!) {
  productUpdateMedia(productId: $productId, media: $media) {
    media { id alt }
    mediaUserErrors { field message }
  }
}
"""

URL_REDIRECT_CREATE = """
mutation urlRedirectCreate($urlRedirect: UrlRedirectInput!) {
  urlRedirectCreate(urlRedirect: $urlRedirect) {
    urlRedirect { id path target }
    userErrors { field message }
  }
}
"""

WEBHOOK_SUBSCRIPTION_CREATE = """
mutation webhookSubscriptionCreate($topic: WebhookSubscriptionTopic!, $webhookSubscription: WebhookSubscriptionInput!) {
  webhookSubscriptionCreate(topic: $topic, webhookSubscription: $webhookSubscription) {
    webhookSubscription { id }
    userErrors { field message }
  }
}
"""
