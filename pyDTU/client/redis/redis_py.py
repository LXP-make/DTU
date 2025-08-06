import redis

# 连接到本地Redis服务器，默认端口为6379
r = redis.Redis(host='localhost', port=6379, db=0, decode_responses=True)
r.delete('mykey')
print(r.get('mykey'))