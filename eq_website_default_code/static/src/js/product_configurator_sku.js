/** Port 19 (Outside Sports): SKU de la variante en el diálogo "Configurar". */
import { Product } from "@sale/js/product/product";

Product.props = {
    ...Product.props,
    default_code: { type: [Boolean, String], optional: true },
};
