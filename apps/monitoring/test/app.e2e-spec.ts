import { Test, TestingModule } from '@nestjs/testing';
import { INestApplication } from '@nestjs/common';
import request from 'supertest';
import { App } from 'supertest/types';
import { AppModule } from './../src/app.module';
import { DatabaseService } from './../src/database/database.service';

describe('AppController (e2e)', () => {
  let app: INestApplication<App>;
  const checkConnection = jest.fn<Promise<void>, []>();

  beforeEach(async () => {
    checkConnection.mockReset().mockResolvedValue(undefined);
    const moduleFixture: TestingModule = await Test.createTestingModule({
      imports: [AppModule],
    })
      .overrideProvider(DatabaseService)
      .useValue({ checkConnection })
      .compile();

    app = moduleFixture.createNestApplication();
    await app.init();
  });

  it('/ (GET)', () => {
    return request(app.getHttpServer())
      .get('/')
      .expect(200)
      .expect('Hello World!');
  });

  it('responde 200 cuando PostgreSQL está disponible', async () => {
    await request(app.getHttpServer()).get('/healthz').expect(200).expect({
      status: 'ok',
      service: 'monitoring',
      database: 'up',
    });
    expect(checkConnection).toHaveBeenCalledTimes(1);
  });

  it('responde 503 cuando PostgreSQL no está disponible', async () => {
    checkConnection.mockRejectedValueOnce(new Error('connection failed'));

    await request(app.getHttpServer()).get('/healthz').expect(503).expect({
      statusCode: 503,
      message: 'PostgreSQL no está disponible',
      error: 'Service Unavailable',
    });
  });

  afterEach(async () => {
    await app.close();
  });
});
