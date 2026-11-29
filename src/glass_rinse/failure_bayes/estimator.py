def train_core(x, y):
    from sklearn.naive_bayes import GaussianNB
    return GaussianNB(var_smoothing=.005).fit(x, y)

def model_value(model, x, ref):
    return model.predict_proba(x)[0, 1]
