import { config, shopifyEnabled } from "../config.js";
import { logger } from "../logger.js";

export interface CatalogProduct {
  titulo: string;
  handle: string;
  tipo: string | null;
  marca: string | null;
  descripcion: string;
  precio: string | null;
  moneda: string | null;
  disponible: boolean;
  etiquetas: string[];
  url: string | null;
  imagen: string | null;
}

const PRODUCT_FIELDS = `
  title
  handle
  productType
  vendor
  description(truncateAt: 600)
  tags
  totalInventory
  featuredImage { url }
  priceRangeV2 { minVariantPrice { amount currencyCode } }
`;

async function shopifyGraphQL<T>(
  query: string,
  variables: Record<string, unknown>,
): Promise<T> {
  const response = await fetch(
    `https://${config.SHOPIFY_SHOP}/admin/api/${config.SHOPIFY_API_VERSION}/graphql.json`,
    {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Shopify-Access-Token": config.SHOPIFY_ADMIN_TOKEN!,
      },
      body: JSON.stringify({ query, variables }),
    },
  );

  if (!response.ok) {
    throw new Error(`Shopify HTTP ${response.status}`);
  }

  const body = (await response.json()) as {
    data?: T;
    errors?: { message: string }[];
  };

  if (body.errors?.length) {
    throw new Error(`Shopify GraphQL: ${body.errors[0]!.message}`);
  }
  if (!body.data) throw new Error("Shopify no devolvió datos");
  return body.data;
}

interface ProductNode {
  title: string;
  handle: string;
  productType: string | null;
  vendor: string | null;
  description: string | null;
  tags: string[];
  totalInventory: number | null;
  featuredImage: { url: string } | null;
  priceRangeV2: {
    minVariantPrice: { amount: string; currencyCode: string };
  } | null;
}

function toCatalogProduct(node: ProductNode): CatalogProduct {
  const price = node.priceRangeV2?.minVariantPrice;
  return {
    titulo: node.title,
    handle: node.handle,
    tipo: node.productType || null,
    marca: node.vendor || null,
    descripcion: (node.description ?? "").trim(),
    precio: price ? price.amount : null,
    moneda: price ? price.currencyCode : null,
    // Shopify devuelve null en totalInventory cuando no se rastrea el stock;
    // en ese caso lo damos por disponible en vez de ocultarlo.
    disponible: node.totalInventory === null || node.totalInventory > 0,
    etiquetas: node.tags,
    url: config.SHOPIFY_STOREFRONT_URL
      ? `${config.SHOPIFY_STOREFRONT_URL.replace(/\/$/, "")}/products/${node.handle}`
      : null,
    imagen: node.featuredImage?.url ?? null,
  };
}

/**
 * Traduce lo que pide el cliente al lenguaje de búsqueda de Shopify.
 * Se filtra siempre por `status:active` para no enseñar borradores.
 */
function buildSearchQuery(params: {
  texto?: string;
  categoria?: string;
}): string {
  const parts = ["status:active"];

  if (params.categoria && params.categoria !== "cualquiera") {
    // Cubre tanto el tipo de producto como una etiqueta, que es como se suele
    // clasificar en las tiendas montadas a mano.
    parts.push(
      `(product_type:${params.categoria}* OR tag:${params.categoria}*)`,
    );
  }

  if (params.texto?.trim()) {
    const words = params.texto
      .trim()
      .split(/\s+/)
      .slice(0, 6)
      .map((word) => word.replace(/["\\()]/g, ""))
      .filter(Boolean);
    for (const word of words) {
      parts.push(`(title:*${word}* OR vendor:*${word}* OR tag:*${word}*)`);
    }
  }

  return parts.join(" AND ");
}

export async function searchProducts(params: {
  texto?: string;
  categoria?: string;
  precioMax?: number;
  precioMin?: number;
  limite?: number;
}): Promise<CatalogProduct[]> {
  if (!shopifyEnabled) {
    logger.warn("Se pidió el catálogo pero Shopify no está configurado");
    return [];
  }

  const limite = Math.min(params.limite ?? 5, 10);
  // Pedimos de más porque el filtro de precio se aplica después.
  const fetchCount = Math.min(limite * 4, 40);

  const data = await shopifyGraphQL<{
    products: { edges: { node: ProductNode }[] };
  }>(
    `query BuscarProductos($query: String!, $first: Int!) {
       products(first: $first, query: $query, sortKey: RELEVANCE) {
         edges { node { ${PRODUCT_FIELDS} } }
       }
     }`,
    {
      query: buildSearchQuery({
        texto: params.texto,
        categoria: params.categoria,
      }),
      first: fetchCount,
    },
  );

  return data.products.edges
    .map((edge) => toCatalogProduct(edge.node))
    .filter((product) => {
      if (params.precioMax === undefined && params.precioMin === undefined) {
        return true;
      }
      if (product.precio === null) return false;
      const amount = Number(product.precio);
      if (Number.isNaN(amount)) return false;
      if (params.precioMax !== undefined && amount > params.precioMax) return false;
      if (params.precioMin !== undefined && amount < params.precioMin) return false;
      return true;
    })
    .slice(0, limite);
}

export async function getProductByHandle(
  handle: string,
): Promise<CatalogProduct | null> {
  if (!shopifyEnabled) return null;

  const data = await shopifyGraphQL<{ productByHandle: ProductNode | null }>(
    `query ObtenerProducto($handle: String!) {
       productByHandle(handle: $handle) { ${PRODUCT_FIELDS} }
     }`,
    { handle },
  );

  return data.productByHandle ? toCatalogProduct(data.productByHandle) : null;
}
