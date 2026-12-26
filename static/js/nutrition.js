"use strict";

// ==================================================
// 1. SHARED HELPER FUNCTIONS
// ==================================================

function createTextElement(tag, text, className = "") {
    const element = document.createElement(tag);
    element.textContent = String(text ?? "");

    if (className) {
        element.classList.add(className);
    }

    return element;
}

async function readJsonResponse(response, fallbackMessage) {
    let data;

    try {
        data = await response.json();
    } catch {
        throw new Error(
            response.ok
                ? "The server returned an invalid response."
                : fallbackMessage
        );
    }

    if (!response.ok) {
        throw new Error(
            data?.error || data?.message || fallbackMessage
        );
    }

    if (data === null || typeof data !== "object") {
        throw new Error("The server returned an invalid response.");
    }

    return data;
}

function getCsrfToken() {
    const meta = document.querySelector(
        'meta[name="csrf-token"]'
    );

    if (!meta) {
        throw new Error("CSRF token not found.");
    }

    return meta.content;
}

function isValidPositiveNumber(value) {
    return Number.isFinite(value) && value > 0;
}

// The database keeps two decimal places, so 0.01 is the smallest quantity.
function isValidQuantity(value) {
    return Number.isFinite(value) && value >= 0.01;
}

function renderNutritionSummary(
    container,
    title,
    calories,
    protein,
    carbs,
    fats
) {
    container.replaceChildren(
        createTextElement("h3", title),
        createTextElement(
            "p",
            `Calories: ${calories.toFixed(2)} kcal`
        ),
        createTextElement(
            "p",
            `Protein: ${protein.toFixed(2)} g`
        ),
        createTextElement(
            "p",
            `Carbohydrates: ${carbs.toFixed(2)} g`
        ),
        createTextElement(
            "p",
            `Fats: ${fats.toFixed(2)} g`
        )
    );
}


// ==================================================
// 2. FOOD SEARCH ELEMENTS
// ==================================================

const foodSearch = document.getElementById("food-search");
const suggestions = document.getElementById("food-suggestions");
const selectedFood = document.getElementById("selected-food");
const mealType = document.getElementById("meal-type");
const addFoodButton = document.getElementById("add-food-btn");

const foodLogList = document.getElementById("food-log-list");
const dailySummary = document.getElementById(
    "daily-nutrition-summary"
);

let selectedFoodData = null;

let latestFoodSearchId = 0;
let latestFoodLogLoadId = 0;


// ==================================================
// 3. SEARCH FOODS
// ==================================================

foodSearch.addEventListener("input", async () => {

    const term = foodSearch.value.trim();

    const requestId = ++latestFoodSearchId;

    suggestions.replaceChildren();

    selectedFoodData = null;
    selectedFood.replaceChildren();

    if (term.length < 2) {
        return;
    }

    try {

        const response = await fetch(
            `/nutrition/search?q=${encodeURIComponent(term)}`
        );

        const foods = await readJsonResponse(
            response,
            "Food search failed."
        );

        if (requestId !== latestFoodSearchId) {
            return;
        }

        if (!Array.isArray(foods)) {
            throw new Error("Invalid food search response.");
        }

        if (foods.length === 0) {
            suggestions.textContent = "No foods found.";
            return;
        }

        foods.forEach(food => {

            const option = createTextElement(
                "div",
                food.food_name,
                "food-suggestion"
            );

            option.addEventListener("click", () => {

                latestFoodSearchId++;

                selectedFoodData = food;

                foodSearch.value = food.food_name;

                suggestions.replaceChildren();

                renderSelectedFood(food);
            });

            suggestions.appendChild(option);
        });

    } catch (error) {

        if (requestId !== latestFoodSearchId) {
            return;
        }

        console.error("Food search error:", error);

        suggestions.textContent =
            error.message || "Unable to search foods.";
    }
});


// ==================================================
// 4. DISPLAY SELECTED FOOD
// ==================================================

function renderSelectedFood(food) {

    selectedFood.replaceChildren();

    selectedFood.append(
        createTextElement("h3", food.food_name),

        createTextElement(
            "p",
            `Standard serving: ${food.serving_size} ${food.serving_unit}`
        )
    );

    const label = document.createElement("label");

    label.htmlFor = "food-quantity";

    label.textContent =
        `Quantity (${food.serving_unit})`;

    const input = document.createElement("input");

    input.type = "number";
    input.id = "food-quantity";
    input.min = "0.01";
    input.max = "999999.99";
    input.step = "any";
    input.value = food.serving_size;

    const result = document.createElement("div");

    result.id = "nutrition-result";

    selectedFood.append(label, input, result);

    input.addEventListener("input", calculateNutrition);

    calculateNutrition();
}


// ==================================================
// 5. CALCULATE SELECTED FOOD NUTRITION
// ==================================================

function calculateNutrition() {

    if (!selectedFoodData) {
        return;
    }

    const input = document.getElementById("food-quantity");

    const result = document.getElementById("nutrition-result");

    if (!input || !result) {
        return;
    }

    const quantity = Number(input.value);

    const serving = Number(selectedFoodData.serving_size);

    if (
        !isValidQuantity(quantity) ||
        quantity > 999999.99
    ) {
        result.textContent =
            "Enter a quantity from 0.01 to 999999.99.";

        return;
    }

    if (!isValidPositiveNumber(serving)) {

        result.textContent = "Invalid serving size.";

        return;
    }

    const multiplier = quantity / serving;

    const values = [
        "calories",
        "protein",
        "carbs",
        "fats"
    ].map(key => Number(selectedFoodData[key]) * multiplier);

    if (!values.every(Number.isFinite)) {

        result.textContent = "Unable to calculate nutrition.";

        return;
    }

    renderNutritionSummary(
        result,
        "Nutrition Summary",
        ...values
    );
}


// ==================================================
// 6. ADD FOOD TO FOOD LOG
// ==================================================

addFoodButton.addEventListener("click", async () => {

    if (!selectedFoodData) {
        alert("Please select a food first.");
        return;
    }

    const input = document.getElementById("food-quantity");

    if (!input) {
        alert("Please select a food first.");
        return;
    }

    const quantity = Number(input.value);

    const meal = mealType.value;

    if (
        !isValidQuantity(quantity) ||
        quantity > 999999.99
    ) {
        alert("Please enter a valid quantity.");
        return;
    }

    if (
        !["Breakfast", "Lunch", "Dinner", "Snack"].includes(meal)
    ) {
        alert("Please select a valid meal type.");
        return;
    }

    addFoodButton.disabled = true;

    try {

        const response = await fetch("/nutrition/log", {

            method: "POST",

            headers: {
                "Content-Type": "application/json",
                "X-CSRFToken": getCsrfToken()
            },

            body: JSON.stringify({
                food_id: selectedFoodData.id,
                quantity: quantity,
                meal_type: meal
            })

        });

        const result = await readJsonResponse(
            response,
            "Unable to save food log."
        );

        alert(result.message || "Food logged successfully.");

        await loadFoodLogs();

    } catch (error) {

        console.error("Food logging error:", error);

        alert(error.message);

    } finally {

        addFoodButton.disabled = false;
    }
});


// ==================================================
// 7. LOAD FOOD LOGS
// ==================================================

async function loadFoodLogs() {

    const requestId = ++latestFoodLogLoadId;

    try {

        const response = await fetch("/nutrition/logs");

        const logs = await readJsonResponse(
            response,
            "Unable to load food logs."
        );

        if (requestId !== latestFoodLogLoadId) {
            return;
        }

        if (!Array.isArray(logs)) {
            throw new Error("Invalid food logs response.");
        }

        foodLogList.replaceChildren();

        if (logs.length === 0) {

            foodLogList.textContent = "No food entries yet.";

            renderNutritionSummary(
                dailySummary,
                "Today's Nutrition",
                0,
                0,
                0,
                0
            );

            return;
        }

        let totals = [0, 0, 0, 0];

        let validCount = 0;

        logs.forEach(log => {

            const quantity = Number(log.quantity);

            const serving = Number(log.serving_size);

            if (
                !isValidPositiveNumber(quantity) ||
                !isValidPositiveNumber(serving)
            ) {
                return;
            }

            const multiplier = quantity / serving;

            const values = [
                "calories",
                "protein",
                "carbs",
                "fats"
            ].map(key => Number(log[key]) * multiplier);

            if (!values.every(Number.isFinite)) {
                return;
            }

            validCount++;

            totals = totals.map(
                (total, index) => total + values[index]
            );

            const item = document.createElement("div");

            item.classList.add("food-log-item");

            item.append(
                createTextElement("h3", log.food_name),

                createTextElement(
                    "p",
                    `Quantity: ${log.quantity} ${log.serving_unit}`
                ),

                createTextElement(
                    "p",
                    `Meal: ${log.meal_type}`
                ),

                createTextElement(
                    "p",
                    `Calories: ${values[0].toFixed(2)} kcal`
                ),

                createTextElement(
                    "p",
                    `Protein: ${values[1].toFixed(2)} g`
                ),

                createTextElement(
                    "p",
                    `Carbs: ${values[2].toFixed(2)} g`
                ),

                createTextElement(
                    "p",
                    `Fats: ${values[3].toFixed(2)} g`
                )
            );

            const edit = createTextElement("button", "Edit");

            edit.type = "button";

            edit.addEventListener("click", () => {
                editFoodLog(log);
            });

            const remove = createTextElement("button", "Delete");

            remove.type = "button";

            remove.addEventListener("click", () => {
                deleteFoodLog(log.id);
            });

            item.append(edit, remove);

            foodLogList.appendChild(item);
        });

        if (!validCount) {
            foodLogList.textContent =
                "No valid food entries to display.";
        }

        renderNutritionSummary(
            dailySummary,
            "Today's Nutrition",
            ...totals
        );

    } catch (error) {

        if (requestId !== latestFoodLogLoadId) {
            return;
        }

        console.error("Food log retrieval error:", error);

        foodLogList.textContent = "Unable to load food logs.";

        renderNutritionSummary(
            dailySummary,
            "Today's Nutrition",
            0,
            0,
            0,
            0
        );
    }
}


// ==================================================
// 8. DELETE FOOD LOG
// ==================================================

async function deleteFoodLog(logId) {

    if (!confirm("Delete this food entry?")) {
        return;
    }

    try {

        const response = await fetch(
            `/nutrition/logs/${logId}`,
            {
                method: "DELETE",

                headers: {
                    "X-CSRFToken": getCsrfToken()
                }
            }
        );

        const result = await readJsonResponse(
            response,
            "Unable to delete food log."
        );

        alert(result.message || "Food log deleted.");

        await loadFoodLogs();

    } catch (error) {

        console.error("Food deletion error:", error);

        alert(error.message);
    }
}


// ==================================================
// 9. EDIT FOOD LOG
// ==================================================

async function editFoodLog(log) {

    const enteredQuantity = prompt(
        "Enter new quantity:",
        log.quantity
    );

    if (enteredQuantity === null) {
        return;
    }

    const quantity = Number(enteredQuantity);

    if (
        !isValidQuantity(quantity) ||
        quantity > 999999.99
    ) {
        alert("Please enter a valid quantity.");
        return;
    }

    const meal = prompt(
        "Enter meal type (Breakfast, Lunch, Dinner, Snack):",
        log.meal_type
    );

    if (meal === null) {
        return;
    }

    const normalizedMeal = meal.trim();

    if (
        !["Breakfast", "Lunch", "Dinner", "Snack"].includes(
            normalizedMeal
        )
    ) {
        alert("Invalid meal type.");
        return;
    }

    try {

        const response = await fetch(
            `/nutrition/logs/${log.id}`,
            {
                method: "PUT",

                headers: {
                    "Content-Type": "application/json",
                    "X-CSRFToken": getCsrfToken()
                },

                body: JSON.stringify({
                    quantity: quantity,
                    meal_type: normalizedMeal
                })
            }
        );

        const result = await readJsonResponse(
            response,
            "Unable to update food log."
        );

        alert(result.message || "Food log updated.");

        await loadFoodLogs();

    } catch (error) {

        console.error("Food update error:", error);

        alert(error.message);
    }
}


// ==================================================
// 10. CUSTOM RECIPE BUILDER ELEMENTS
// ==================================================

const recipeNameInput = document.getElementById("recipe-name");

const recipeServingsInput = document.getElementById(
    "recipe-servings"
);

const ingredientSearch = document.getElementById(
    "ingredient-search"
);

const ingredientSuggestions = document.getElementById(
    "ingredient-suggestions"
);

const recipeIngredientsContainer = document.getElementById(
    "recipe-ingredients"
);

const recipeNutrition = document.getElementById(
    "recipe-nutrition"
);

const saveRecipeButton = document.getElementById(
    "save-recipe-btn"
);

const recipeMessage = document.getElementById(
    "recipe-message"
);

let selectedIngredients = [];

let latestIngredientSearchId = 0;


// ==================================================
// 11. SEARCH RECIPE INGREDIENTS
// ==================================================

ingredientSearch.addEventListener("input", async () => {

    const term = ingredientSearch.value.trim();

    const requestId = ++latestIngredientSearchId;

    ingredientSuggestions.replaceChildren();

    if (term.length < 2) {
        return;
    }

    try {

        const response = await fetch(
            `/nutrition/search?q=${encodeURIComponent(term)}&ingredient_only=1`
        );

        const foods = await readJsonResponse(
            response,
            "Ingredient search failed."
        );

        if (requestId !== latestIngredientSearchId) {
            return;
        }

        if (!Array.isArray(foods)) {
            throw new Error("Invalid ingredient search response.");
        }

        if (foods.length === 0) {

            ingredientSuggestions.textContent =
                "No ingredients found.";

            return;
        }

        foods.forEach(food => {

            const option = createTextElement(
                "div",
                `${food.food_name} (${food.serving_size} ${food.serving_unit})`,
                "food-suggestion"
            );

            option.addEventListener("click", () => {

                latestIngredientSearchId++;

                addRecipeIngredient(food);

                ingredientSearch.value = "";

                ingredientSuggestions.replaceChildren();
            });

            ingredientSuggestions.appendChild(option);
        });

    } catch (error) {

        if (requestId !== latestIngredientSearchId) {
            return;
        }

        console.error("Ingredient search error:", error);

        ingredientSuggestions.textContent =
            error.message || "Unable to search ingredients.";
    }
});


// ==================================================
// 12. ADD INGREDIENT TO RECIPE
// ==================================================

function addRecipeIngredient(food) {

    if (selectedIngredients.length >= 30) {

        alert("You can add a maximum of 30 ingredients.");

        return;
    }

    const serving = Number(food.serving_size);

    const nutrition = [
        food.calories,
        food.protein,
        food.carbs,
        food.fats
    ].map(Number);

    if (
        !isValidPositiveNumber(serving) ||
        !nutrition.every(Number.isFinite)
    ) {

        alert(
            "This ingredient has invalid nutrition information."
        );

        return;
    }

    selectedIngredients.push({

        food_id: food.id,

        food_name: food.food_name,

        serving_size: serving,

        serving_unit: food.serving_unit,

        calories: nutrition[0],

        protein: nutrition[1],

        carbs: nutrition[2],

        fats: nutrition[3],

        quantity: serving

    });

    renderRecipeIngredients();
}


// ==================================================
// 13. DISPLAY SELECTED RECIPE INGREDIENTS
// ==================================================

function renderRecipeIngredients() {

    recipeIngredientsContainer.replaceChildren();

    if (selectedIngredients.length === 0) {

        recipeIngredientsContainer.textContent =
            "No ingredients added yet.";
    }

    selectedIngredients.forEach((ingredient, index) => {

        const item = document.createElement("div");

        item.classList.add("recipe-ingredient-item");

        const label = document.createElement("label");

        label.textContent =
            `${ingredient.food_name} — quantity (${ingredient.serving_unit}): `;

        const input = document.createElement("input");

        input.type = "number";

        input.min = "0.01";

        input.max = "100000";

        input.step = "any";

        input.value = ingredient.quantity;

        input.addEventListener("input", () => {

            ingredient.quantity = Number(input.value);

            calculateRecipeNutrition();
        });

        label.appendChild(input);

        const remove = createTextElement(
            "button",
            "Remove"
        );

        remove.type = "button";

        remove.addEventListener("click", () => {

            selectedIngredients.splice(index, 1);

            renderRecipeIngredients();
        });

        item.append(label, remove);

        recipeIngredientsContainer.appendChild(item);
    });

    calculateRecipeNutrition();
}


// ==================================================
// 14. CALCULATE CUSTOM RECIPE NUTRITION
// ==================================================

function calculateRecipeNutrition() {

    const servings = Number(recipeServingsInput.value);

    if (
        !Number.isInteger(servings) ||
        servings < 1 ||
        servings > 100
    ) {

        recipeNutrition.textContent =
            "Enter a valid serving count (1–100).";

        return;
    }

    const totals = [0, 0, 0, 0];

    for (const ingredient of selectedIngredients) {

        if (
            !isValidQuantity(ingredient.quantity) ||
            ingredient.quantity > 100000 ||
            !isValidPositiveNumber(ingredient.serving_size)
        ) {

            recipeNutrition.textContent =
                "Each ingredient quantity must be from 0.01 to 100000.";

            return;
        }

        const multiplier =
            ingredient.quantity / ingredient.serving_size;

        [
            ingredient.calories,
            ingredient.protein,
            ingredient.carbs,
            ingredient.fats
        ].forEach((value, index) => {

            totals[index] += value * multiplier;
        });
    }

    if (!totals.every(Number.isFinite)) {

        recipeNutrition.textContent =
            "Unable to calculate recipe nutrition.";

        return;
    }

    renderNutritionSummary(
        recipeNutrition,
        "Nutrition Per Serving",
        ...totals.map(value => value / servings)
    );
}


// ==================================================
// 15. UPDATE RECIPE NUTRITION WHEN SERVINGS CHANGE
// ==================================================

recipeServingsInput.addEventListener(
    "input",
    calculateRecipeNutrition
);


// ==================================================
// 16. SAVE CUSTOM RECIPE
// ==================================================

saveRecipeButton.addEventListener("click", async () => {

    const name = recipeNameInput.value.trim();

    const servings = Number(recipeServingsInput.value);

    if (!name) {

        alert("Please enter a recipe name.");

        return;
    }

    if (name.length > 100) {

        alert("Recipe name cannot exceed 100 characters.");

        return;
    }

    if (
        !Number.isInteger(servings) ||
        servings < 1 ||
        servings > 100
    ) {

        alert("Servings must be between 1 and 100.");

        return;
    }

    if (selectedIngredients.length === 0) {

        alert("Please add at least one ingredient.");

        return;
    }

    for (const ingredient of selectedIngredients) {

        if (
            !isValidQuantity(ingredient.quantity) ||
            ingredient.quantity > 100000
        ) {

            alert(
                `Enter a valid quantity for ${ingredient.food_name} (maximum 100000).`
            );

            return;
        }
    }

    saveRecipeButton.disabled = true;

    recipeMessage.textContent = "Saving recipe...";

    try {

        const response = await fetch(
            "/nutrition/custom-food",
            {

                method: "POST",

                headers: {
                    "Content-Type": "application/json",
                    "X-CSRFToken": getCsrfToken()
                },

                body: JSON.stringify({

                    recipe_name: name,

                    servings: servings,

                    ingredients: selectedIngredients.map(item => ({

                        food_id: item.food_id,

                        quantity: item.quantity

                    }))

                })

            }
        );

        const result = await readJsonResponse(
            response,
            "Unable to save recipe."
        );

        recipeMessage.textContent =
            `Recipe "${result.recipe_name || name}" saved successfully!`;

        alert("Custom recipe created successfully.");

        // Reset recipe builder after successful save.

        recipeNameInput.value = "";

        recipeServingsInput.value = "1";

        ingredientSearch.value = "";

        selectedIngredients = [];

        ingredientSuggestions.replaceChildren();

        renderRecipeIngredients();

    } catch (error) {

        console.error("Recipe saving error:", error);

        recipeMessage.textContent = error.message;

    } finally {

        saveRecipeButton.disabled = false;
    }
});


// ==================================================
// 17. INITIAL PAGE LOAD
// ==================================================

loadFoodLogs();

renderRecipeIngredients();