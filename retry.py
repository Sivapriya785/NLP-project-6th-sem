import time
import random
import logging
from functools import wraps

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

def retry_with_backoff(retries=3, backoff_in_seconds=1):
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            x = 0
            while True:
                try:
                    return func(*args, **kwargs)
                except Exception as e:
                    if x == retries:
                        logger.error(f"Failed after {retries} retries.")
                        raise e
                    
                    sleep = (backoff_in_seconds * 2 ** x + 
                             random.uniform(0, 1))
                    logger.warning(f"Error: {e}. Retrying in {sleep:.2f} seconds...")
                    time.sleep(sleep)
                    x += 1
        return wrapper
    return decorator
