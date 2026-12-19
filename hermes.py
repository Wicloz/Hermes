from selenium import webdriver
from selenium.webdriver.common.by import By
from selenium.webdriver.firefox.options import Options
from time import sleep
from sqlalchemy.orm import Session
from settings import ENGINE, TWITTER_TOKEN
from database import Link, Tweet, Tasks, WebhookMode
from datetime import datetime, timezone
import requests
from jinja2 import Template
from selenium.common.exceptions import NoSuchElementException, StaleElementReferenceException


def get_first_new_window(browser, exclude):
    for window in browser.window_handles:
        if window not in exclude:
            return window
    return None


def run_after_browser_open(browser, session):
    browser.get('https://x.com/')
    browser.add_cookie({
        'name': 'auth_token',
        'value': TWITTER_TOKEN,
        'domain': '.x.com',
    })

    registered_windows = set(browser.window_handles)
    twitter_user_windows = {}
    browser.get('about:blank')

    while True:
        for username, window in twitter_user_windows.items():
            browser.switch_to.window(window)

            links = session.query(Link).filter(Link.twitter_username == username).all()

            if not links:
                browser.close()
                registered_windows.remove(window)
                twitter_user_windows.pop(username)
                continue

            browser.execute_script('window.scrollTo(0, 1000);')
            sleep(2)
            browser.execute_script('window.scrollTo(0, 0000);')
            sleep(8)

            for tweet in reversed(browser.find_elements(By.TAG_NAME, 'article')[:10]):
                try:
                    # X dropped <time>; the permalink is the status link showing the relative time ("8h")
                    href = tweet.find_element(By.XPATH, './/a[contains(@href, "/status/")][normalize-space()]').get_attribute('href')
                except (NoSuchElementException, StaleElementReferenceException):
                    continue

                _, _, _, tweet_user, _, tweet_id = href.split('?')[0].split('/')[:6]
                # Snowflake ID -> creation time; truncated to seconds like the old <time> value
                time = datetime.fromtimestamp(((int(tweet_id) >> 22) + 1288834974657) // 1000, timezone.utc).replace(tzinfo=None)
                print(f'Found timeline item from {username} at {time}')

                result = session.query(Tweet).filter(
                    (Tweet.timeline_when == time) & (Tweet.timeline_user == username)
                ).first()

                if result is None:
                    result = Tweet(timeline_user=username, timeline_when=time,
                                   tweet_user=tweet_user, tweet_id=tweet_id)
                    session.add(result)
                    session.commit()

                    print(f'> New tweet "{tweet_id}" by "{tweet_user}" registered')

                for link in links:
                    if session.query(Tasks).filter(
                        (Tasks.link_id == link.id) & (Tasks.tweet_id == result.id)
                    ).count():
                        continue

                    message = Template(link.template).render(tweet=result)

                    if link.webhook_type == WebhookMode.DISCORD:
                        response = requests.post(link.webhook_url, json={'content': message})

                    if link.webhook_type == WebhookMode.ROCKETCHAT:
                        response = requests.post(link.webhook_url, json={'text': message})

                    if response.ok:
                        session.add(Tasks(link_id=link.id, tweet_id=result.id))
                        session.commit()

        for username in session.query(Link.twitter_username).distinct():
            username, = username

            if username in twitter_user_windows:
                continue

            browser.execute_script(f'window.open("https://x.com/{username}");')
            twitter_user_windows[username] = get_first_new_window(browser, registered_windows)
            registered_windows.add(twitter_user_windows[username])


if __name__ == '__main__':
    options = Options()
    options.add_argument('--headless')
    options.add_argument('--disable-gpu')

    with webdriver.Firefox(options=options) as driver:
        with Session(ENGINE) as session:
            run_after_browser_open(driver, session)
