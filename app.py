from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    abort,
    flash
)

import mysql.connector
from mysql.connector import Error, IntegrityError
import os
from decimal import Decimal, InvalidOperation


# ==========================================
# NORTHSTAR SUPPLY CO.
# INVENTORY MANAGEMENT APPLICATION
# ==========================================

app = Flask(__name__)

# Used for displaying temporary success/error messages.
# Keep this secret outside your source code.
app.secret_key = os.environ.get(
    "FLASK_SECRET_KEY",
    "local-development-only-change-me"
)


# ==========================================
# DATABASE CONNECTION
# ==========================================

def get_db_connection():

    return mysql.connector.connect(
        host="localhost",
        user="root",
        password=os.environ["MYSQL_PASSWORD"],
        database="NorthStarInventory"
    )


# ==========================================
# PRODUCT INPUT VALIDATION
# ==========================================

def validate_product_form(form):

    product_name = form.get("product_name", "").strip()
    sku = form.get("sku", "").strip()

    if not product_name:
        raise ValueError("Product name cannot be empty.")

    if not sku:
        raise ValueError("SKU cannot be empty.")

    if len(product_name) > 150:
        raise ValueError("Product name is too long.")

    if len(sku) > 50:
        raise ValueError("SKU is too long.")

    try:
        category_id = int(form.get("category_id", ""))
        supplier_id = int(form.get("supplier_id", ""))

        unit_cost = Decimal(form.get("unit_cost", ""))
        selling_price = Decimal(form.get("selling_price", ""))

        reorder_point = int(form.get("reorder_point", ""))
        safety_stock = int(form.get("safety_stock", ""))

    except (ValueError, TypeError, InvalidOperation):
        raise ValueError(
            "Please enter valid numbers in all numeric fields."
        )

    if category_id <= 0 or supplier_id <= 0:
        raise ValueError("Please select a valid category and supplier.")

    if not unit_cost.is_finite() or not selling_price.is_finite():
        raise ValueError("Prices must be finite numbers.")

    if unit_cost < 0 or selling_price < 0:
        raise ValueError("Prices cannot be negative.")

    if unit_cost > Decimal("99999999.99"):
        raise ValueError("Unit cost exceeds the database limit.")

    if selling_price > Decimal("99999999.99"):
        raise ValueError("Selling price exceeds the database limit.")

    if unit_cost.as_tuple().exponent < -2:
        raise ValueError("Unit cost cannot exceed two decimal places.")

    if selling_price.as_tuple().exponent < -2:
        raise ValueError("Selling price cannot exceed two decimal places.")

    if reorder_point < 0 or safety_stock < 0:
        raise ValueError("Inventory thresholds cannot be negative.")

    if reorder_point > 2147483647 or safety_stock > 2147483647:
        raise ValueError("Inventory thresholds are too large.")

    return (
        product_name,
        sku,
        category_id,
        supplier_id,
        unit_cost,
        selling_price,
        reorder_point,
        safety_stock
    )


# ==========================================
# DASHBOARD
# ==========================================

@app.route("/")
def home():

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    try:

        cursor.execute("""
            SELECT
                COUNT(DISTINCT i.PRODUCT_ID) AS total_products,
                COALESCE(SUM(i.QUANTITY_ON_HAND), 0)
                    AS total_units,
                COALESCE(
                    SUM(i.QUANTITY_ON_HAND * p.UNIT_COST),
                    0
                ) AS total_inventory_value
            FROM INVENTORY i
            JOIN PRODUCT p
                ON i.PRODUCT_ID = p.PRODUCT_ID
        """)

        summary = cursor.fetchone()

        cursor.execute("""
            SELECT COUNT(*) AS low_stock_count
            FROM INVENTORY i
            JOIN PRODUCT p
                ON i.PRODUCT_ID = p.PRODUCT_ID
            WHERE i.QUANTITY_ON_HAND < p.REORDER_POINT
        """)

        low_stock = cursor.fetchone()

        cursor.execute("""
            SELECT
                w.WAREHOUSE_NAME,
                COALESCE(SUM(i.QUANTITY_ON_HAND), 0)
                    AS total_units,
                COALESCE(
                    SUM(i.QUANTITY_ON_HAND * p.UNIT_COST),
                    0
                ) AS inventory_value
            FROM WAREHOUSE w
            LEFT JOIN INVENTORY i
                ON w.WAREHOUSE_ID = i.WAREHOUSE_ID
            LEFT JOIN PRODUCT p
                ON i.PRODUCT_ID = p.PRODUCT_ID
            GROUP BY
                w.WAREHOUSE_ID,
                w.WAREHOUSE_NAME
            ORDER BY inventory_value DESC
        """)

        warehouses = cursor.fetchall()

    finally:
        cursor.close()
        connection.close()

    return render_template(
        "dashboard.html",
        summary=summary,
        low_stock=low_stock,
        warehouses=warehouses
    )


# ==========================================
# INVENTORY PAGE
# ==========================================

@app.route("/inventory")
def inventory():

    search = request.args.get("search", "").strip()
    warehouse = request.args.get("warehouse", "all")
    status = request.args.get("status", "all")
    sort = request.args.get("sort", "name")

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    try:

        query = """
            SELECT
                p.PRODUCT_ID,
                p.PRODUCT_NAME,
                p.SKU,
                w.WAREHOUSE_ID,
                w.WAREHOUSE_NAME,
                i.QUANTITY_ON_HAND,
                p.REORDER_POINT,
                p.UNIT_COST,
                i.QUANTITY_ON_HAND * p.UNIT_COST
                    AS INVENTORY_VALUE

            FROM INVENTORY i

            JOIN PRODUCT p
                ON i.PRODUCT_ID = p.PRODUCT_ID

            JOIN WAREHOUSE w
                ON i.WAREHOUSE_ID = w.WAREHOUSE_ID

            WHERE 1 = 1
        """

        parameters = []

        # Search by product name or SKU
        if search:

            query += """
                AND (
                    p.PRODUCT_NAME LIKE %s
                    OR p.SKU LIKE %s
                )
            """

            parameters.extend([
                f"%{search}%",
                f"%{search}%"
            ])

        # Warehouse filter
        if warehouse != "all":

            query += """
                AND w.WAREHOUSE_ID = %s
            """

            parameters.append(warehouse)

        # Stock status filter
        if status == "low":

            query += """
                AND i.QUANTITY_ON_HAND < p.REORDER_POINT
            """

        elif status == "good":

            query += """
                AND i.QUANTITY_ON_HAND >= p.REORDER_POINT
            """

        # Safe sorting options
        sort_options = {
            "name": "p.PRODUCT_NAME ASC",
            "quantity_low": "i.QUANTITY_ON_HAND ASC",
            "quantity_high": "i.QUANTITY_ON_HAND DESC",
            "value_high": "INVENTORY_VALUE DESC",
            "value_low": "INVENTORY_VALUE ASC"
        }

        query += " ORDER BY " + sort_options.get(
            sort,
            "p.PRODUCT_NAME ASC"
        )

        cursor.execute(query, tuple(parameters))
        inventory_data = cursor.fetchall()

        cursor.execute("""
            SELECT
                WAREHOUSE_ID,
                WAREHOUSE_NAME
            FROM WAREHOUSE
            ORDER BY WAREHOUSE_NAME
        """)

        warehouses = cursor.fetchall()

    finally:
        cursor.close()
        connection.close()

    return render_template(
        "inventory.html",
        inventory=inventory_data,
        warehouses=warehouses,
        search=search,
        selected_warehouse=warehouse,
        selected_status=status,
        selected_sort=sort
    )


# ==========================================
# PRODUCT MANAGEMENT
# ==========================================

@app.route("/products")
def products():

    search = request.args.get("search", "").strip()

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    try:

        cursor.execute("""
            SELECT
                p.PRODUCT_ID,
                p.PRODUCT_NAME,
                p.SKU,
                p.CATEGORY_ID,
                p.SUPPLIER_ID,
                c.CATEGORY_NAME,
                s.SUPPLIER_NAME,
                p.UNIT_COST,
                p.SELLING_PRICE,
                p.REORDER_POINT,
                p.SAFETY_STOCK,
                p.ACTIVE

            FROM PRODUCT p

            JOIN CATEGORY c
                ON p.CATEGORY_ID = c.CATEGORY_ID

            JOIN SUPPLIER s
                ON p.SUPPLIER_ID = s.SUPPLIER_ID

            WHERE (
                p.PRODUCT_NAME LIKE %s
                OR p.SKU LIKE %s
            )

            ORDER BY p.PRODUCT_NAME
        """, (
            f"%{search}%",
            f"%{search}%"
        ))

        product_data = cursor.fetchall()

        cursor.execute("""
            SELECT CATEGORY_ID, CATEGORY_NAME
            FROM CATEGORY
            ORDER BY CATEGORY_NAME
        """)

        categories = cursor.fetchall()

        cursor.execute("""
            SELECT SUPPLIER_ID, SUPPLIER_NAME
            FROM SUPPLIER
            ORDER BY SUPPLIER_NAME
        """)

        suppliers = cursor.fetchall()

    finally:
        cursor.close()
        connection.close()

    return render_template(
        "products.html",
        products=product_data,
        categories=categories,
        suppliers=suppliers,
        search=search
    )


# ==========================================
# ADD PRODUCT
# ==========================================

@app.route("/products/add", methods=["POST"])
def add_product():

    try:
        product_data = validate_product_form(request.form)

    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("products"))

    connection = get_db_connection()
    cursor = connection.cursor()

    try:

        cursor.execute("""
            INSERT INTO PRODUCT (
                PRODUCT_NAME,
                SKU,
                CATEGORY_ID,
                SUPPLIER_ID,
                UNIT_COST,
                SELLING_PRICE,
                REORDER_POINT,
                SAFETY_STOCK
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        """, product_data)

        connection.commit()

        flash("Product added successfully.", "success")

    except IntegrityError:
        connection.rollback()
        flash(
            "Unable to add product. Check that the SKU is unique "
            "and the category and supplier exist.",
            "error"
        )

    except Error:
        connection.rollback()
        app.logger.exception("Failed to add product")
        flash("A database error occurred.", "error")

    finally:
        cursor.close()
        connection.close()

    return redirect(url_for("products"))


# ==========================================
# EDIT PRODUCT
# ==========================================

@app.route(
    "/products/<int:product_id>/edit",
    methods=["GET", "POST"]
)
def edit_product(product_id):

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    try:

        if request.method == "POST":

            try:
                product_data = validate_product_form(request.form)

            except ValueError as error:
                flash(str(error), "error")
                return redirect(
                    url_for("edit_product", product_id=product_id)
                )

            try:

                cursor.execute("""
                    UPDATE PRODUCT
                    SET
                        PRODUCT_NAME = %s,
                        SKU = %s,
                        CATEGORY_ID = %s,
                        SUPPLIER_ID = %s,
                        UNIT_COST = %s,
                        SELLING_PRICE = %s,
                        REORDER_POINT = %s,
                        SAFETY_STOCK = %s
                    WHERE PRODUCT_ID = %s
                """, product_data + (product_id,))

                if cursor.rowcount == 0:
                    connection.rollback()

                    cursor.execute("""
                        SELECT PRODUCT_ID
                        FROM PRODUCT
                        WHERE PRODUCT_ID = %s
                    """, (product_id,))

                    if cursor.fetchone() is None:
                        abort(404)

                else:
                    connection.commit()

                flash("Product updated successfully.", "success")

            except IntegrityError:
                connection.rollback()
                flash(
                    "Unable to update product. Check the SKU, "
                    "category, and supplier.",
                    "error"
                )

                return redirect(
                    url_for("edit_product", product_id=product_id)
                )

            except Error:
                connection.rollback()
                app.logger.exception("Failed to update product")
                flash("A database error occurred.", "error")

                return redirect(
                    url_for("edit_product", product_id=product_id)
                )

            return redirect(url_for("products"))

        cursor.execute("""
            SELECT *
            FROM PRODUCT
            WHERE PRODUCT_ID = %s
        """, (product_id,))

        product = cursor.fetchone()

        if product is None:
            abort(404)

        cursor.execute("""
            SELECT CATEGORY_ID, CATEGORY_NAME
            FROM CATEGORY
            ORDER BY CATEGORY_NAME
        """)

        categories = cursor.fetchall()

        cursor.execute("""
            SELECT SUPPLIER_ID, SUPPLIER_NAME
            FROM SUPPLIER
            ORDER BY SUPPLIER_NAME
        """)

        suppliers = cursor.fetchall()

    finally:
        cursor.close()
        connection.close()

    return render_template(
        "edit_product.html",
        product=product,
        categories=categories,
        suppliers=suppliers
    )


# ==========================================
# ACTIVATE / DEACTIVATE PRODUCT
# ==========================================

@app.route(
    "/products/<int:product_id>/toggle",
    methods=["POST"]
)
def toggle_product(product_id):

    connection = get_db_connection()
    cursor = connection.cursor()

    try:

        cursor.execute("""
            UPDATE PRODUCT
            SET ACTIVE = NOT ACTIVE
            WHERE PRODUCT_ID = %s
        """, (product_id,))

        if cursor.rowcount == 0:
            connection.rollback()
            abort(404)

        connection.commit()

        flash("Product status updated.", "success")

    except Error:
        connection.rollback()
        app.logger.exception("Failed to change product status")
        flash("Unable to update product status.", "error")

    finally:
        cursor.close()
        connection.close()

    return redirect(url_for("products"))

# ==========================================
# SUPPLIER MANAGEMENT
# ==========================================

@app.route("/suppliers")
def suppliers():

    search = request.args.get("search", "").strip()

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    try:
        cursor.execute("""
            SELECT
                s.SUPPLIER_ID,
                s.SUPPLIER_NAME,
                s.CONTACT_NAME,
                s.EMAIL,
                s.PHONE,
                s.CITY,
                s.STATE,
                s.LEAD_TIME_DAYS,
                COUNT(p.PRODUCT_ID) AS PRODUCT_COUNT,
                AVG(p.UNIT_COST) AS AVG_UNIT_COST

            FROM SUPPLIER s

            LEFT JOIN PRODUCT p
                ON s.SUPPLIER_ID = p.SUPPLIER_ID

            WHERE
                s.SUPPLIER_NAME LIKE %s
                OR s.CONTACT_NAME LIKE %s

            GROUP BY
                s.SUPPLIER_ID,
                s.SUPPLIER_NAME,
                s.CONTACT_NAME,
                s.EMAIL,
                s.PHONE,
                s.CITY,
                s.STATE,
                s.LEAD_TIME_DAYS

            ORDER BY s.SUPPLIER_NAME
        """, (f"%{search}%", f"%{search}%"))

        supplier_data = cursor.fetchall()

    finally:
        cursor.close()
        connection.close()

    return render_template(
        "suppliers.html",
        suppliers=supplier_data,
        search=search
    )


# ==========================================
# VALIDATE SUPPLIER INFORMATION
# ==========================================

def validate_supplier_form(form):

    name = form.get("supplier_name", "").strip()
    contact = form.get("contact_name", "").strip()
    email = form.get("email", "").strip()
    phone = form.get("phone", "").strip()
    city = form.get("city", "").strip()
    state = form.get("state", "").strip().upper()

    try:
        lead_time = int(form.get("lead_time_days", ""))
    except (ValueError, TypeError):
        raise ValueError("Lead time must be a whole number.")

    if not name:
        raise ValueError("Supplier name is required.")

    if len(name) > 100:
        raise ValueError("Supplier name is too long.")

    if len(contact) > 100:
        raise ValueError("Contact name is too long.")

    if len(email) > 150:
        raise ValueError("Email is too long.")

    if len(phone) > 20:
        raise ValueError("Phone number is too long.")

    if len(city) > 100:
        raise ValueError("City is too long.")

    if state and (len(state) != 2 or not state.isalpha()):
        raise ValueError("State must contain two letters.")

    if lead_time < 0 or lead_time > 2147483647:
        raise ValueError("Lead time must be a valid nonnegative integer.")

    return (
        name,
        contact or None,
        email or None,
        phone or None,
        city or None,
        state or None,
        lead_time
    )


# ==========================================
# ADD SUPPLIER
# ==========================================

@app.route("/suppliers/add", methods=["POST"])
def add_supplier():

    try:
        data = validate_supplier_form(request.form)

    except ValueError as error:
        flash(str(error), "error")
        return redirect(url_for("suppliers"))

    connection = get_db_connection()
    cursor = connection.cursor()

    try:
        cursor.execute("""
            INSERT INTO SUPPLIER (
                SUPPLIER_NAME,
                CONTACT_NAME,
                EMAIL,
                PHONE,
                CITY,
                STATE,
                LEAD_TIME_DAYS
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
        """, data)

        connection.commit()
        flash("Supplier added successfully.", "success")

    except Error:
        connection.rollback()
        app.logger.exception("Failed to add supplier")
        flash("Unable to add supplier.", "error")

    finally:
        cursor.close()
        connection.close()

    return redirect(url_for("suppliers"))


# ==========================================
# EDIT SUPPLIER
# ==========================================

@app.route(
    "/suppliers/<int:supplier_id>/edit",
    methods=["GET", "POST"]
)
def edit_supplier(supplier_id):

    connection = get_db_connection()
    cursor = connection.cursor(dictionary=True)

    try:

        if request.method == "POST":

            try:
                data = validate_supplier_form(request.form)

            except ValueError as error:
                flash(str(error), "error")
                return redirect(
                    url_for("edit_supplier", supplier_id=supplier_id)
                )

            try:
                cursor.execute("""
                    UPDATE SUPPLIER
                    SET
                        SUPPLIER_NAME = %s,
                        CONTACT_NAME = %s,
                        EMAIL = %s,
                        PHONE = %s,
                        CITY = %s,
                        STATE = %s,
                        LEAD_TIME_DAYS = %s
                    WHERE SUPPLIER_ID = %s
                """, data + (supplier_id,))

                connection.commit()
                flash("Supplier updated successfully.", "success")

            except Error:
                connection.rollback()
                app.logger.exception("Failed to update supplier")
                flash("Unable to update supplier.", "error")

            return redirect(url_for("suppliers"))

        cursor.execute("""
            SELECT *
            FROM SUPPLIER
            WHERE SUPPLIER_ID = %s
        """, (supplier_id,))

        supplier = cursor.fetchone()

        if supplier is None:
            abort(404)

        cursor.execute("""
            SELECT PRODUCT_NAME, SKU, UNIT_COST
            FROM PRODUCT
            WHERE SUPPLIER_ID = %s
            ORDER BY PRODUCT_NAME
        """, (supplier_id,))

        supplier_products = cursor.fetchall()

    finally:
        cursor.close()
        connection.close()

    return render_template(
        "edit_supplier.html",
        supplier=supplier,
        supplier_products=supplier_products
    )

# ==========================================
# RUN APPLICATION
# ==========================================

if __name__ == "__main__":
    app.run(debug=True)