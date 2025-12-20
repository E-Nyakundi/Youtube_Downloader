from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.chrome.options import Options
import time

def load_cookies(cookie_file='cookies.txt'):
    """Load cookies from file and add to the Selenium session."""
    options = Options()
    options.add_argument("--headless")  # Optional: Run in headless mode (without GUI)
    options.add_argument("--disable-gpu")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")

    driver = webdriver.Chrome(options=options)
    driver.get("https://www.youtube.com")

    # Wait for the page to load
    time.sleep(3)

    # Load cookies from file and add to the browser session
    with open(cookie_file, "r") as f:
        cookies = f.readlines()
        for cookie in cookies:
            cookie_parts = cookie.strip().split("\t")
            cookie_dict = {
                'domain': cookie_parts[0],
                'path': cookie_parts[2],
                'secure': cookie_parts[3] == 'TRUE',
                'expiry': int(cookie_parts[4]) if cookie_parts[4] != '0' else None,
                'name': cookie_parts[5],
                'value': cookie_parts[6]
            }
            driver.add_cookie(cookie_dict)

    # Refresh the page after adding cookies to maintain the session
    driver.refresh()
    time.sleep(3)

    # You are now logged in and can proceed with any automated actions on YouTube
    print("Logged in with cookies.")

    # Do your automated tasks here (e.g., download video)

    # Close the browser
    driver.quit()

# Call the function to log in using cookies
load_cookies('cookies.txt')
